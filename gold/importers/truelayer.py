import asyncio
from collections import defaultdict
import datetime
from dataclasses import dataclass
from decimal import Decimal
import aiohttp.web
import json
import logging
import time
import re
import secrets
import sys
from typing import Any
import urllib.parse
import webbrowser

from gold import rules
import httpx
from rich.pretty import pretty_repr

from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils


def format_iso_datetime(timestamp_s: float) -> str:
    return datetime.datetime.fromtimestamp(int(timestamp_s), datetime.UTC).isoformat()


@dataclass
class Transaction:
    timestamp: datetime.datetime
    pending: bool
    description: str
    transaction_type: str
    transaction_category: str
    transaction_classification: list
    amount: Decimal
    currency: str
    transaction_id: str
    meta: dict
    payee: str | None = None
    provider_transaction_id: str | None = None
    normalised_provider_transaction_id: str | None = None
    merchant_name: str | None = None
    running_balance: Decimal | None = None
    running_currency: str | None = None

    @property
    def key(self):
        if self.provider_transaction_id:
            # Most providers provide an immutable transaction id
            if self.meta.get("provider_category") == "EXCHANGE":
                # Currency exchange transactions generate multiple postings for the same transaction
                return data.hash_key(self.provider_transaction_id, self.currency)
            else:
                return data.hash_key(self.provider_transaction_id)
        # Amex doesn't, so use mutable
        return data.hash_key(self.transaction_id)

    @property
    def loose_key(self):
        return data.hash_key(self.timestamp.strftime("%Y-%m-%d"), str(self.amount))

    def __str__(self) -> str:
        return f"""{self.timestamp} '{self.payee}' "{self.description}" {self.currency}{self.amount}"""


def loose_key(posting: models.Posting, days: int):
    # Date only, amount
    # transaction id and payee are not invariant for Amex pending->confirmed
    timestamp = posting.timestamp + datetime.timedelta(days=days)
    return data.hash_key(
        timestamp.strftime("%Y-%m-%d"),
        str(posting.amount),
    )


def make_transaction(row: dict, pending: bool = False):
    row = dict(row)
    row["pending"] = pending
    row["timestamp"] = utils.parse_timestamp(row["timestamp"])
    row["amount"] = Decimal("{:.2f}".format(row["amount"]))
    # Ensure credit cards set sign correctly
    sign = Decimal("1") if row["transaction_type"] == "CREDIT" else Decimal("-1")
    row["amount"] = row["amount"].copy_sign(sign)
    if bal := row.get("running_balance"):
        row["running_balance"] = Decimal("{:.2f}".format(bal["amount"]))
        row["running_currency"] = bal["currency"]
    provider_reference = row["meta"].get("provider_reference")
    description = row["description"]
    meta = row["meta"]
    payee = None
    # TODO: migrate to rules
    if provider_reference and re.sub(r"\s+", " ", provider_reference) == description:
        # Firstdirect
        description = provider_reference[18:]
        payee = provider_reference[:18].strip()
    if row.get("merchant_name"):
        payee = row["merchant_name"]
    elif "counter_party_preferred_name" in meta:
        payee = meta["counter_party_preferred_name"]
    elif "provider_merchant_name" in meta:
        payee = meta["provider_merchant_name"]
    elif description and not payee:
        # Swap over if only description
        payee, description = description, payee

    row["payee"] = payee
    row["description"] = description

    return Transaction(**row)


@dataclass
class Balance:
    update_timestamp: datetime.datetime
    currency: str
    current: Decimal


def make_balance(row: dict):
    return Balance(
        update_timestamp=utils.parse_timestamp(row["update_timestamp"]),
        current=Decimal("{:.2f}".format(row["current"])),
        currency=row["currency"],
    )


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    async def run(self, conn: db.Connection, cfg: config.Importer, force: bool):
        source = Source(self.cfg, cfg.source)
        with conn.begin() as tx:
            return await source.process(tx, force)


DEFAULT_TIMEOUT_CONFIG = httpx.Timeout(timeout=30.0)  # slow Amex


def write_transactions(transactions: list[Transaction], account: str, pending: bool):
    """debugging"""
    with open("transactions.jl", "a+") as f:
        for t in transactions:
            f.write(
                json.dumps(
                    {
                        "pending": pending,
                        "account": account,
                        "key": t.key.decode("ascii", "replace"),
                        "provider_transaction_id": t.provider_transaction_id,
                        "transaction_id": t.transaction_id,
                        "timestamp": t.timestamp,
                        "transaction": t,
                    },
                    default=str,
                )
            )
            f.write("\n")


class Source:
    def __init__(self, cfg: config.Config, key: str):
        self.logger = logging.getLogger(key)
        self.cfg = cfg
        self.key = key
        self.state_path = cfg.data / f"truelayer.{key}.state"
        if self.state_path.exists():
            self._load_state()
        else:
            self.state = {}
        assert self.cfg.truelayer
        self.oauth_manager = _OAuthManager(key, self.cfg.truelayer, self.logger, self.state)

    def _load_state(self):
        with self.state_path.open("r") as f:
            self.state = json.load(f)

    def _save_state(self):
        with self.state_path.open("w") as f:
            json.dump(self.state, f, indent=2, sort_keys=True)

    async def process(self, tx: db.Transaction, force: bool):
        if not force:
            if last_refresh := self.state.get("last_refresh"):
                last_refresh = datetime.datetime.fromtimestamp(last_refresh)
                age = datetime.datetime.now() - last_refresh
                if age < datetime.timedelta(hours=8):
                    self.logger.info("Skipped (Last refresh: %s)", last_refresh)
                    return utils.ImportStats()

        await self.oauth_manager.get_access_token()
        self._save_state()

        types = set(self.state) & set(["accounts", "cards"])
        if not types or force:
            await self._update_accounts()

        entries = []
        for typ in types:
            for account_id, cfg in self.state[typ].items():
                account = tx.query(models.Account).lookup(name=cfg["account"])

                self.logger.debug(f"Fetching {cfg['account']} ({account_id})")
                pending = await self._fetch_transactions(account_id, cfg, typ, True)
                confirmed = await self._fetch_transactions(account_id, cfg, typ, False)

                previous_pending = list(tx.query(models.Posting).filter_by(account_id=account.id, pending=True))

                # Remove already confirmed transactions from list to be unable to match previous pending postings
                new_confirmed = []
                for trn in confirmed:
                    existing_posting = next(iter(tx.query(models.Posting).filter_by(key=trn.key, pending=False)), None)
                    if not existing_posting:
                        new_confirmed.append(trn)

                new_transactions, confirmations, rescinded = self.deduplicate_logic(
                    pending, new_confirmed, previous_pending
                )
                self.logger.info(
                    "% -10s Pending%- 2d Confirmed%- 4d New%- 2d Confirmations%- 2d Rescinded%- 2d "
                    "Pending postings%- 2d",
                    cfg["account"].split(":")[-1],
                    len(pending),
                    len(confirmed),
                    len(new_confirmed),
                    len(confirmations),
                    len(rescinded),
                    len(previous_pending),
                )

                # New transactions => AddPostingEntry
                for trn in new_transactions:
                    # self.logger.debug(trn)
                    transaction = None
                    if trn.meta.get("provider_category") == "EXCHANGE":
                        # Pair currency exchange transactions automatically
                        transaction = trn.provider_transaction_id

                    posting = self.transaction_to_posting(trn, cfg["account"])
                    entry = data.AddPostingEntry(posting, cfg["account"], transaction)
                    entries.append(entry)

                # Confirmations => UpdatePostingEntry
                for posting, ctrn in confirmations:
                    entries.append(self.update_pending_entry(posting, ctrn, cfg["account"]))

                # Rescinded => DeletePostingEntry
                for posting in rescinded:
                    entry = data.DeletePostingEntry(posting.key)
                    entries.append(entry)

                if utils.assertion_due(tx, cfg["account"], utils.utcnow()):
                    # add assertions periodically
                    balance = await self._fetch_balance(account_id, cfg, typ)
                    assertion = models.Assertion(
                        id=None,
                        timestamp=balance.update_timestamp,
                        account_id=None,
                        amount=balance.current,
                        currency=balance.currency,
                    )
                    entry = data.AddAssertionEntry(assertion, cfg["account"])
                    entries.append(entry)

        self.state["last_refresh"] = int(time.time())
        self._save_state()

        entries = data.dedup_entries(tx, entries)
        if not entries:
            return utils.ImportStats()

        journal = data.Journal.open(self.cfg)
        created = journal.log(
            tx,
            entries,
            description=f"Truelayer fetch for {self.key}",
            source={"truelayer": self.key},
        )
        postings = [e.posting for e in entries if isinstance(e, data.AddPostingEntry)]
        return utils.ImportStats.postings(postings, created)

    def deduplicate_logic(
        self,
        pending: list[Transaction],
        confirmed: list[Transaction],
        previous_pending: list[models.Posting],
    ):
        pending = [trn for trn in pending if not trn.amount.is_zero()]  # Ignore card checks
        pending_by_key = {trn.key: trn for trn in pending}

        confirmed_by_key = {trn.key: [trn] for trn in confirmed}
        # Loose key could duplicate, so values should be a list
        confirmed_by_loose_key = defaultdict(list)
        for trn in confirmed:
            confirmed_by_loose_key[trn.loose_key].append(trn)

        # write_transactions(pending, self.key, True)
        # write_transactions(confirmed, self.key, False)

        # Compare previous to current pending transactions
        confirmations = []
        rescinded = []
        for posting in previous_pending:
            if posting.key in pending_by_key:
                self.logger.debug("Still pending: %s", posting)
                del pending_by_key[posting.key]
                continue

            # No longer pending transactions:
            # - Has it become a confirmed transaction
            # Well behaved providers may be a match on key
            # Less well behaved providers may be a loose match
            # Some providers update the transaction date when confirmed, so try loose keys for
            # a few next days to match the posted transaction date. Allowing 2 days to confirm, plus up to 3
            # non-working days, allows up to 5 days offset.
            exact_methods = [("exact", confirmed_by_key, posting.key)]
            loose_methods = [
                ("loose %d" % days, confirmed_by_loose_key, loose_key(posting, days)) for days in range(-1, 6)
            ]
            for method, lookup, key in exact_methods + loose_methods:
                if ctrns := lookup.get(key):
                    ctrn = ctrns.pop(0)
                    self.logger.debug(f"Confirmed pending ({method}): %s => confirmed: %s", posting, ctrn)
                    del confirmed_by_key[ctrn.key]
                    confirmations.append((posting, ctrn))
                    break
            else:
                # Previously pending transaction gone
                self.logger.debug("Pending rescinded: %s", posting)
                rescinded.append(posting)

        new_transactions = list(pending_by_key.values())
        new_transactions.extend(value for values in confirmed_by_key.values() for value in values)
        new_transactions.sort(key=lambda t: t.timestamp)
        for trn in new_transactions:
            self.logger.debug(f"New (pending:%s): %s", trn.pending, trn)

        return new_transactions, confirmations, rescinded

    def update_pending_entry(self, posting: models.Posting, trn: Transaction, account: str):
        # Update a pending Posting to confirmed transaction
        updates: dict[str, Any] = {"pending": False}
        if posting.key != trn.key:
            updates["key"] = trn.key
        new_posting = self.transaction_to_posting(trn, account)
        if posting.payee != new_posting.payee:
            updates["payee"] = new_posting.payee
        if posting.description != new_posting.description:
            updates["description"] = new_posting.description
        entry = data.UpdatePostingEntry(posting.key, updates)
        return entry

    def transaction_to_posting(self, trn: Transaction, account: str) -> models.Posting:
        posting = models.Posting(
            id=None,
            key=trn.key,
            account_id=None,
            timestamp=trn.timestamp,
            payee=trn.payee,
            description=trn.description,
            amount=trn.amount,
            currency=trn.currency,
            cost_amount=trn.amount,
            cost_currency=trn.currency,
            transaction_id=None,
            pending=trn.pending,
        )
        posting = rules.apply(self.cfg.rules, posting, account)
        return posting

    async def _auth_headers(self) -> dict[str, str]:
        token = await self.oauth_manager.get_access_token()
        return {"Authorization": f"Bearer {token}"}

    async def _update_accounts(self) -> None:
        types = set(self.state) & set(["accounts", "cards"])
        if not types:
            types = ("accounts", "cards")

        for typ in types:
            self.logger.info("Fetching %s...", typ)
            url = f"https://api.truelayer.com/data/v1/{typ}"
            async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_CONFIG) as client:
                r = await client.get(url, headers=await self._auth_headers())
            if r.status_code != httpx.codes.OK:
                self.logger.warning("Could not fetch %s: %s", typ, r.text)
                continue

            config_accounts = self.state.setdefault(typ, {})
            accounts = r.json()["results"]
            self.logger.info("%d accounts", len(accounts))
            for account in accounts:
                config_account = config_accounts.setdefault(account["account_id"], {})
                config_account.setdefault("name", account["display_name"])
                config_account.setdefault("liability", typ == "cards" and account["card_type"] == "CREDIT")
                config_account.setdefault("enabled", True)
                # TODO: UI prompt
                bank = self.key.title()
                if "account" not in config_account:
                    if typ == "cards" and account["card_type"] == "CREDIT":
                        config_account["account"] = f"Liabilities:{bank}:CreditCard"
                    else:
                        config_account["account"] = f"Assets:{bank}:Current"
                config_account.setdefault("from", int(time.time()) - self.CUTOFF)

        self._save_state()

    CUTOFF = 86400 * 89

    def _time_range_params(self, account: dict[str, Any]):
        # After the initial setup window, you can only request last 89 days transactions.
        now = time.time()
        cutoff = now - self.CUTOFF
        if account["from"] < cutoff:
            account["from"] = cutoff
        return {
            "from": format_iso_datetime(account["from"]),
            "to": format_iso_datetime(now),
        }

    async def _fetch_transactions(
        self, account_id: str, account: dict[str, Any], typ: str, is_pending: bool
    ) -> list[Transaction]:
        url = f"https://api.truelayer.com/data/v1/{typ}/{account_id}/transactions"
        if is_pending:
            url += "/pending"
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_CONFIG) as client:
            r = await client.get(
                url,
                headers=await self._auth_headers(),
                params=self._time_range_params(account),
            )
        if r.status_code != httpx.codes.OK:
            self.logger.error("Error fetching transactions: %s", r.text)
            r.raise_for_status()
        results = r.json().get("results", [])
        # self.logger.debug("results:\n%s", pretty_repr(results))
        transactions = [make_transaction(result, is_pending) for result in results]
        count = len(transactions)
        # Post filter, as some providers don't honour the from
        transactions = [t for t in transactions if t.timestamp >= datetime.datetime.utcfromtimestamp(account["from"])]
        if len(transactions) != count:
            self.logger.debug("Filtered %d transactions", count - len(transactions))
        return transactions

    async def _fetch_balance(self, account_id: str, account: dict[str, Any], typ: str) -> Balance:
        url = f"https://api.truelayer.com/data/v1/{typ}/{account_id}/balance"
        self.logger.info(f'Fetching balance for {account["account"]} ' f"({account_id}).")
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_CONFIG) as client:
            r = await client.get(
                url,
                headers=await self._auth_headers(),
                params=self._time_range_params(account),
            )
        if r.status_code != httpx.codes.OK:
            self.logger.error("Error fetching balance: %s", r.text)
            r.raise_for_status()
        results = r.json().get("results", [])
        self.logger.info(f"Fetched {len(results)} balances for " f'{account["name"]} ({account_id}).')
        self.logger.debug("balances:\n%s", pretty_repr(results))
        return make_balance(results[-1])


class _OAuthManager:
    ADDRESS = "127.0.0.1"
    PORT = 3000
    REDIRECT_URI = "http://localhost:3000/callback"

    lock = asyncio.Lock()

    def __init__(self, name: str, cfg: config.Truelayer, logger: logging.Logger, state: dict):
        self.name = name
        self.cfg = cfg
        self.logger = logger
        self.state = state

    async def get_access_token(self) -> str:
        if access_token := self._get_valid_access_token():
            return access_token
        await self._refresh_access_token()
        if access_token := self._get_valid_access_token():
            return access_token
        await self._request_access_token()
        if access_token := self._get_valid_access_token():
            return access_token
        raise RuntimeError("Unable to get a valid access token.")

    def _get_valid_access_token(self) -> str | None:
        """Get access token from config file."""

        access_token = self.state.get("access_token")
        expiry_time = self.state.get("access_token_expiry_time")
        now = int(time.time())
        if access_token and expiry_time and expiry_time > now:
            return access_token
        return None

    async def _refresh_access_token(self) -> None:
        """Refresh access token with refresh token."""

        refresh_token = self.state.get("refresh_token", None)
        if not refresh_token:
            self.logger.debug("Failed to refresh access token: refresh token not available.")
            return
        await self._grant_access_token(refresh_token=refresh_token)

    async def _request_access_token(self) -> None:
        """Get access token with regular OAuth flow."""

        self.logger.info("Attempt to request access token with regular OAuth flow.")
        code = await self._request_code()
        await self._grant_access_token(code=code)
        self.logger.info("Successfully requested access token.")

    async def _grant_access_token(self, code: str | None = None, refresh_token: str | None = None) -> None:
        """Grant access token with code or refresh_token."""

        req = {
            "client_id": self.cfg.client_id,
            "client_secret": self.cfg.client_secret,
        }
        if code:
            self.logger.debug("Attempt to grant access token.")
            req["grant_type"] = "authorization_code"
            req["redirect_uri"] = self.REDIRECT_URI
            req["code"] = code
        elif refresh_token:
            self.logger.debug("Attempt to refresh access token.")
            req["grant_type"] = "refresh_token"
            req["refresh_token"] = refresh_token
        else:
            raise AssertionError("unreachable code")

        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_CONFIG) as client:
            r = await client.post("https://auth.truelayer.com/connect/token", data=req)
        if r.status_code != httpx.codes.OK:
            self.logger.warning(f'Failed to grant access token: server returns {r.status_code}:\n"{r.text}"')
            if r.status_code == httpx.codes.UNAUTHORIZED or (
                r.status_code == httpx.codes.BAD_REQUEST and r.json().get("error") == "invalid_grant"
            ):
                return
            r.raise_for_status()
        data = r.json()
        self.state["access_token"] = data["access_token"]
        self.state["access_token_expiry_time"] = int(time.time()) + data["expires_in"]
        self.state["refresh_token"] = data["refresh_token"]
        self.logger.debug("Successfully granted access token.")

    async def _request_code(self) -> str:
        """Get the code to redeem access token with regular OAuth flow."""

        done = asyncio.Event()
        state = secrets.token_urlsafe(16)
        code = None
        auth_link = self._build_auth_link(state)
        logger = self.logger

        def html_response(message: str):
            html = f"""<html>
<body>
<h1>🪙 Gold</h1>
<p>{message}</p>
</body>
</html>
"""
            return aiohttp.web.Response(
                text=html,
                content_type="text/html",
            )

        async def index_handler(request):
            resp = html_response(f"You need to authenticate for <b>'{self.name}'</b>. You'll be redirected very soon.")
            refresh = f"6;{auth_link}"
            resp.headers["Refresh"] = refresh
            return resp

        async def callback_handler(request):
            logger.info("OAuth response received.")

            body = await request.text()
            data = dict(urllib.parse.parse_qsl(body))
            received_state = data.get("state")
            received_code = data.get("code")

            if received_code and received_state == state:
                nonlocal code
                code = received_code
                done.set()
                return html_response("You can now close this tab.")

            if received_state != state:
                logger.warning("OAuth response state mismatches.")
            elif not received_code:
                logger.warning("OAuth response missing code.")

            raise aiohttp.web.HTTPFound(auth_link)

        # Ensure only a single oauth process is running at once
        async with self.lock:
            app = aiohttp.web.Application()
            app.add_routes(
                [
                    aiohttp.web.get("/", index_handler),
                    aiohttp.web.post("/callback", callback_handler),
                ]
            )
            runner = aiohttp.web.AppRunner(app)
            await runner.setup()
            site = aiohttp.web.TCPSite(runner, self.ADDRESS, self.PORT)
            await site.start()
            self.logger.info(f"OAuth server listening at {self.ADDRESS}:{self.PORT}")

            index_link = f"http://{self.ADDRESS}:{self.PORT}/"
            self.logger.info(f"Opening link in web browser: {index_link}")
            webbrowser.open_new(index_link)

            # TODO: modal dialog from ui
            print(
                f"Please navigate to the following URL to complete the "
                f"authorization process:\n\n"
                f"{index_link}\n\n",
                file=sys.stderr,
            )

            self.logger.info("Awaiting code")
            await done.wait()

            self.logger.debug("Closing HTTP server")
            await runner.cleanup()

        assert code
        return code

    def _build_auth_link(self, state: str) -> str:
        qs = urllib.parse.urlencode(
            {
                "response_type": "code",
                "response_mode": "form_post",
                "client_id": self.cfg.client_id,
                "redirect_uri": self.REDIRECT_URI,
                "scope": " ".join(
                    [
                        "accounts",
                        "cards",
                        "transactions",
                        "balance",
                        "offline_access",
                    ]
                ),
                "state": state,
            }
        )
        return f"https://auth.truelayer.com/?{qs}"


def create(cfg: config.Config):
    return Importer(cfg)
