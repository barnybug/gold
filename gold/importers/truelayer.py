import argparse
import datetime
from dataclasses import dataclass
from decimal import Decimal
import http.server
import json
import logging
import time
import re
import secrets
import sys
from typing import Any, Optional
import urllib.parse
import webbrowser

import requests
from rich.pretty import pretty_repr

from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils


def format_iso_datetime(timestamp_s: float) -> str:
    return datetime.datetime.utcfromtimestamp(int(timestamp_s)).isoformat()


@dataclass
class Transaction:
    timestamp: datetime.datetime
    description: str
    transaction_type: str
    transaction_category: str
    transaction_classification: list
    amount: Decimal
    currency: str
    transaction_id: str
    meta: dict
    payee: str | None = None
    provider_transaction_id: Optional[str] = None
    normalised_provider_transaction_id: Optional[str] = None
    merchant_name: Optional[str] = None
    running_balance: Optional[Decimal] = None
    running_currency: Optional[str] = None


def make_transaction(row: dict):
    row["timestamp"] = utils.parse_timestamp(row["timestamp"])
    row["amount"] = Decimal("%.02f" % row["amount"])
    # Ensure credit cards set sign correctly
    sign = Decimal("1") if row["transaction_type"] == "CREDIT" else Decimal("-1")
    row["amount"] = row["amount"].copy_sign(sign)
    if bal := row.get("running_balance"):
        row["running_balance"] = Decimal("%.02f" % bal["amount"])
        row["running_currency"] = bal["currency"]
    provider_reference = row["meta"].get("provider_reference")
    description = row["description"]
    meta = row["meta"]
    payee = None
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

    if payee and payee.lower().endswith(description.lower()):
        # Remove redundant description
        description = ""
    if payee and description.lower().startswith(payee.lower()):
        description = description[len(payee) :].strip()
    row["payee"] = payee
    row["description"] = description

    return Transaction(**row)


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    def run(self, conn: db.Connection, args: argparse.Namespace):
        stats = utils.ImportStats()
        sources = args.source if args.source else self.cfg.truelayer.banks
        for key in sources:
            source = Source(self.cfg, key)
            with conn.begin() as tx:
                stats += source.process(tx)
        return stats


class Source:
    def __init__(self, cfg: config.Config, key: str):
        self.logger = logging.getLogger(f"truelayer.{key}")
        self.cfg = cfg
        self.key = key
        self.state_path = cfg.data / f"truelayer.{key}.state"
        if self.state_path.exists():
            self._load_state()
        else:
            self.state = {}
        self.oauth_manager = _OAuthManager(self.cfg.truelayer, self.state)

    def _load_state(self):
        with self.state_path.open("r") as f:
            self.state = json.load(f)

    def _save_state(self):
        with self.state_path.open("w") as f:
            json.dump(self.state, f, indent=2, sort_keys=True)

    def process(self, tx: db.Transaction):
        self.oauth_manager.get_access_token()
        self._save_state()

        if not ("accounts" in self.state or "cards" in self.state):
            self._update_accounts()

        entries = []
        for typ in ("accounts", "cards"):
            if typ not in self.state:
                continue

            for account_id, cfg in self.state[typ].items():
                print(f"Fetching {cfg['account']} \"{cfg['name']}\"")
                transactions = self._fetch_transactions(account_id, cfg, typ, False)
                # Do NOT fetch pending transactions - they're subject to change which in all likelihood will
                # create duplicates

                journal = data.Journal.open(self.cfg)
                transactions.sort(key=lambda t: t.timestamp)
                for trn in transactions:
                    self.logger.debug(trn)
                    transaction = None
                    if trn.provider_transaction_id:
                        # Most providers provide an immutable transaction id
                        if trn.meta.get("provider_category") == "EXCHANGE":
                            # Currency exchange transactions generate multiple postings for the same transaction
                            transaction = trn.provider_transaction_id
                            key = data.hash_key(
                                trn.provider_transaction_id, trn.currency
                            )
                        else:
                            key = data.hash_key(trn.provider_transaction_id)
                    else:
                        # Amex doesn't, so use mutable
                        key = data.hash_key(trn.transaction_id)

                    posting = models.Posting(
                        id=None,
                        key=key,
                        account_id=None,
                        timestamp=trn.timestamp,
                        payee=trn.payee,
                        description=trn.description,
                        amount=trn.amount,
                        currency=trn.currency,
                        cost_amount=trn.amount,
                        cost_currency=trn.currency,
                        transaction_id=None,
                    )
                    entry = data.AddPostingEntry(posting, cfg["account"], transaction)
                    entries.append(entry)

        entries = data.dedup_entries(tx, entries)
        print("%d new entries" % len(entries))
        if not entries:
            return utils.ImportStats()

        created = journal.log(
            tx,
            entries,
            description=f"Truelayer fetch for {self.key}",
            source={"truelayer": self.key},
        )
        return utils.ImportStats.postings([e.posting for e in entries], created)

    @property
    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.oauth_manager.access_token}"}

    def _update_accounts(self) -> None:
        for typ in ("accounts", "cards"):
            url = f"https://api.truelayer.com/data/v1/{typ}"
            r = requests.get(url, headers=self._auth_headers)
            if not r.ok:
                logging.warning("Could not fetch %s: %s", typ, r.text)
                continue

            config_accounts = self.state.setdefault(typ, {})
            accounts = r.json()["results"]
            for account in accounts:
                config_account = config_accounts.setdefault(account["account_id"], {})
                config_account.setdefault("name", account["display_name"])
                config_account.setdefault(
                    "liability", typ == "cards" and account["card_type"] == "CREDIT"
                )
                config_account.setdefault("enabled", True)
                if "account" not in config_account:
                    config_account["account"] = input(
                        f"Account for '{account['display_name']}': "
                    )
                config_account.setdefault("from", int(time.time()) - 86400 * 90)

        self._save_state()

    def _fetch_transactions(
        self, account_id: str, account: dict[str, Any], typ: str, is_pending: bool
    ) -> list[Transaction]:
        url = f"https://api.truelayer.com/data/v1/{typ}/{account_id}/transactions"
        if is_pending:
            url += "/pending"
        log_transaction = "pending transactions" if is_pending else "transactions"
        self.logger.info(
            f'Fetching {log_transaction} for account {account["name"]} '
            f"({account_id})."
        )
        r = requests.get(
            url,
            headers=self._auth_headers,
            params={
                "from": format_iso_datetime(account["from"]),
                "to": format_iso_datetime(time.time()),
            },
        )
        if not r.ok:
            self.logger.error("Error fetching transactions: %s", r.text)
            r.raise_for_status()
        results = r.json().get("results", [])
        self.logger.info(
            f"Fetched {len(results)} {log_transaction} for account "
            f'{account["name"]} ({account_id}).'
        )
        self.logger.debug("results:\n%s", pretty_repr(results))
        transactions = [make_transaction(result) for result in results]
        count = len(transactions)
        # Post filter, as some providers don't honour the from
        transactions = [
            t
            for t in transactions
            if t.timestamp >= datetime.datetime.utcfromtimestamp(account["from"])
        ]
        if len(transactions) != count:
            self.logger.debug("Filtered %d transactions", count - len(transactions))
        return transactions


#     def _fetch_balances(
#             self,
#             account_id: str,
#             account: dict[str, Any],
#             typ: str) -> list[dict[str, Any]]:
#         url = {
#             'accounts': f'https://api.truelayer.com/data/v1/accounts/{account_id}/balance',
#             'cards': f'https://api.truelayer.com/data/v1/cards/{account_id}/balance',
#         }
#         self.logger.info(
#             f'Fetching balance for account {account["name"]} ({account_id}).')
#         r = requests.get(url[typ], headers=self._auth_headers)
#         if not r.ok:
#             logging.error('Error fetching balance: %s', r.text)
#             r.raise_for_status()
#         balances = r.json().get('results', [])
#         logging.info(
#             f'Fetched {len(balances)} balance entries for account '
#             f'{account["name"]} ({account_id}).')
#         return balances


#     def _fetch_all_transactions(self) -> list[Directive]:
#         entries: list[Directive] = []
#         for typ in ACCOUNT_TYPES:
#             for account_id, account in self.state[typ].items():
#                 if not account['enabled']:
#                     continue
#                 truelayer_txns = self._fetch_transactions(
#                     account_id, account, typ, False)
#                 time_txns = [
#                     (
#                         dateutil.parser.parse(truelayer_txn['timestamp']),
#                         self._transform_transaction(
#                             truelayer_txn, account['beancount_account']))
#                     for truelayer_txn in truelayer_txns
#                 ]
#                 pending_truelayer_txns = self._fetch_transactions(
#                     account_id, account, typ, True)
#                 pending_time_txns = [
#                     (
#                         dateutil.parser.parse(truelayer_txn['timestamp']),
#                         self._transform_transaction(
#                             truelayer_txn, account['beancount_account'], True))
#                     for truelayer_txn in pending_truelayer_txns
#                 ]
#                 entries.extend(txn for _, txn in time_txns)
#                 entries.extend(txn for _, txn in pending_time_txns)

#                 balances = self._fetch_balances(account_id, account, typ)
#                 for balance in balances:
#                     entries.append(self._transform_balance(
#                         balance, account, time_txns, pending_time_txns))
#         return entries

#     def _transform_balance(
#             self,
#             truelayer_balance: dict[str, Any],
#             account: dict[str, Any],
#             time_txns: list[tuple[datetime.datetime, Transaction]],
#             pending_time_txns: list[tuple[datetime.datetime, Transaction]],
#     ) -> Balance:
#         """Transforms TrueLayer Balance to beancount Balance.

#         Balance from TrueLayer can be effective at the middle of a day with
#         pending transactions ignored, while beancount balance assertions
#         must be applied at the beginning of a day and pending transactions
#         are taken into account.

#         It is not always possible to get pending transactions. If that is not
#         available balance assertions may have to be corrected retrospectively.
#         """

#         balance_time = dateutil.parser.parse(
#             truelayer_balance['update_timestamp']).astimezone()
#         assertion_time = datetime.datetime.combine(
#             balance_time, datetime.time.min, balance_time.tzinfo)

#         txns_to_remove = [
#             txn
#             for t, txn in time_txns
#             if assertion_time <= t < balance_time
#         ]
#         inventory_to_remove = inventory.Inventory()
#         for txn in txns_to_remove:
#             for posting in txn.postings:
#                 inventory_to_remove.add_position(posting)
#         amount_to_remove = inventory_to_remove.get_currency_units(
#             truelayer_balance['currency'])

#         txns_to_add = [
#             txn
#             for t, txn in pending_time_txns
#             if t < assertion_time
#         ]
#         inventory_to_add = inventory.Inventory()
#         for txn in txns_to_add:
#             for posting in txn.postings:
#                 inventory_to_add.add_position(posting)
#         amount_to_add = inventory_to_add.get_currency_units(
#             truelayer_balance['currency'])

#         number = currency_to_decimal(truelayer_balance['current'])
#         if account['liability']:
#             number = -number
#         number += amount_to_add.number
#         number -= amount_to_remove.number
#         return Balance(
#             meta=new_metadata('', 0),
#             date=assertion_time.date(),
#             account=account['beancount_account'],
#             amount=Amount(number, truelayer_balance['currency']),
#             tolerance=None,
#             diff_amount=None,
#         )

#     def _transform_transaction(
#             self,
#             truelayer_txn: dict[str, Any],
#             beancount_account: str,
#             is_pending: bool = False) -> Transaction:
#         """Transforms TrueLayer Transaction to beancount Transaction."""

#         number = abs(currency_to_decimal(truelayer_txn['amount']))
#         if truelayer_txn['transaction_type'] == 'DEBIT':
#             number = -number
#         elif truelayer_txn['transaction_type'] == 'CREDIT':
#             pass
#         else:
#             assert False

#         posting = Posting(
#             account=beancount_account,
#             units=Amount(number, truelayer_txn['currency']),
#             cost=None,
#             price=None,
#             flag=None,
#             meta=None,
#         )
#         payee = (
#             truelayer_txn.get('merchant_name', None) or
#             truelayer_txn['meta'].get('provider_merchant_name', None))
#         return Transaction(
#             meta=new_metadata('', 0),
#             date=dateutil.parser.parse(truelayer_txn['timestamp']).astimezone().date(),
#             flag='!' if is_pending else '*',
#             payee=payee,
#             narration=truelayer_txn['description'],
#             tags=set(),
#             links=set(),
#             postings=[posting],
#         )


class _OAuthManager:
    ADDRESS = "127.0.0.1"
    PORT = 3000
    REDIRECT_URI = "http://localhost:3000/callback"

    def __init__(self, cfg: config.Truelayer, state: dict):
        self.cfg = cfg
        self.state = state

    @property
    def access_token(self) -> str:
        return self.get_access_token()

    def get_access_token(self) -> str:
        access_token = self._get_valid_access_token()
        if access_token:
            return access_token
        self._refresh_access_token()
        access_token = self._get_valid_access_token()
        if access_token:
            return access_token
        self._request_access_token()
        access_token = self._get_valid_access_token()
        if access_token:
            return access_token
        raise RuntimeError("Unable to get a valid access token.")

    def _get_valid_access_token(self) -> Optional[str]:
        """Get access token from config file."""

        access_token = self.state.get("access_token")
        expiry_time = self.state.get("access_token_expiry_time")
        now = int(time.time())
        if access_token and expiry_time and expiry_time > now:
            return access_token
        return None

    def _refresh_access_token(self) -> None:
        """Refresh access token with refresh token."""

        logging.info("Attempt to refresh access token.")
        refresh_token = self.state.get("refresh_token", None)
        if not refresh_token:
            logging.info("Failed to refresh access token: refresh token not available.")
            return
        self._grant_access_token(refresh_token=refresh_token)

    def _request_access_token(self) -> None:
        """Get access token with regular OAuth flow."""

        logging.info("Attempt to request access token with regular OAuth flow.")
        code = self._request_code()
        self._grant_access_token(code=code)
        logging.info("Successfully requested access token.")

    def _grant_access_token(
        self, code: Optional[str] = None, refresh_token: Optional[str] = None
    ) -> None:
        """Grant access token with code or refresh_token."""

        logging.info("Attempt to grant access token.")
        req = {
            "client_id": self.cfg.client_id,
            "client_secret": self.cfg.client_secret,
        }
        if code:
            req["grant_type"] = "authorization_code"
            req["redirect_uri"] = self.REDIRECT_URI
            req["code"] = code
        elif refresh_token:
            req["grant_type"] = "refresh_token"
            req["refresh_token"] = refresh_token
        else:
            assert False
        r = requests.post("https://auth.truelayer.com/connect/token", req)
        if r.status_code != 200:
            logging.warning(
                f"Failed to grant access token: server returns " f"{r.status_code}"
            )
            return
        data = r.json()
        self.state["access_token"] = data["access_token"]
        self.state["access_token_expiry_time"] = int(time.time()) + data["expires_in"]
        self.state["refresh_token"] = data["refresh_token"]
        logging.info("Successfully granted access token.")

    def _request_code(self) -> str:
        """Get the code to redeem access token with regular OAuth flow."""

        state = secrets.token_urlsafe(16)
        code = None
        auth_link = None

        class HttpHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                logging.info("OAuth response received.")
                length = int(self.headers.get("Content-Length"))
                body = self.rfile.read(length).decode("utf-8")
                data = dict(urllib.parse.parse_qsl(body))
                received_state = data.get("state")
                received_code = data.get("code")

                if received_code and received_state == state:
                    nonlocal code
                    code = received_code
                    self.send_response(200)
                    response = b"You can now close this tab.\n"
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)
                else:
                    if received_state != state:
                        logging.warning("OAuth response state mismatches.")
                    elif not received_code:
                        logging.warning("OAuth response misses code.")
                    self.send_response(302)
                    assert auth_link
                    self.send_header("Location", auth_link)

        httpd = http.server.HTTPServer((self.ADDRESS, self.PORT), HttpHandler)
        socketname = httpd.socket.getsockname()
        logging.info(f"OAuth server listening at {socketname}")
        auth_link = self._build_auth_link(state)
        webbrowser.open_new(auth_link)

        print(
            f"Please navigate to the following URL to complete the "
            f"authorization process:\n\n"
            f"{auth_link}\n\n"
            f"If you are unable to visit the link on the same "
            f"host that this script is running on, you might need to "
            f"forward TCP port {socketname[1]} to the host where the "
            f"browser will be running on during the process.",
            file=sys.stderr,
        )

        while not code:
            httpd.handle_request()
        httpd.server_close()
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
