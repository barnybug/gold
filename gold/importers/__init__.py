import abc
import asyncio
import datetime
import inspect
import logging
import pickle
from collections import defaultdict
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

from textual.reactive import reactive

from .. import config, data, db
from ..models import Account, Posting
from ..utils import ImportStats


def loose_key(posting: Posting, days: int):
    # Date only, amount
    # transaction id and payee are not invariant for Amex pending->confirmed
    timestamp = posting.timestamp + datetime.timedelta(days=days)
    return data.hash_key(
        timestamp.strftime("%Y-%m-%d"),
        str(posting.amount),
    )


class Manager:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.importers = []

    def create(self):
        for icfg in self.cfg.importers:
            try:
                mod = __import__(f"gold.importers.{icfg.module}", fromlist=["gold.importers"])
                importer = mod.Importer(self.cfg, icfg)
                self.importers.append(importer)
            except Exception:
                logging.exception("Failed to create importer %s (%s)", icfg.module, icfg.source)
                continue

        self.imported_accounts = [a for i in self.importers for a in i.accounts]

    async def check_all(self, conn: db.Connection, force: bool):
        awaitables = []

        async def call_importer(importer: Importer):
            try:
                result = importer.run(conn, force=force)
                if inspect.isawaitable(result):
                    return await result
                return result
            except Exception as ex:
                importer.logger.exception("Importer failed: %s", ex)
            return None

        awaitables = [call_importer(importer) for importer in self.importers if not importer.icfg.manual]
        return awaitables


class Importer(abc.ABC):
    last_status = reactive(str)

    def __init__(self, cfg: config.Config, icfg: config.Importer):
        super().__init__()
        self.cfg = cfg
        self.icfg = icfg

        self.logger = logging.getLogger(self.id)
        self.state_path = cfg.data / f"{self.id}.state"
        self._load_state()

    @property
    def id(self):
        if "/" in self.icfg.source:
            path = Path(self.icfg.source)
            name = path.parent.name.lower()
            return f"{self.icfg.module}.{name}"
        return f"{self.icfg.module}.{self.icfg.source}"

    @property
    def accounts(self):
        if self.icfg.account:
            return [self.icfg.account]
        if self.icfg.accounts:
            return self.icfg.accounts.values()
        return []

    def _load_state(self):
        if not self.state_path.exists():
            self.state = {}
            return
        with self.state_path.open("rb") as f:
            self.state = pickle.load(f)  # noqa

    def _save_state(self, refreshed=False):
        if refreshed:
            self.state["last_refresh"] = datetime.datetime.utcnow()
        with self.state_path.open("wb") as f:
            pickle.dump(self.state, f)

    def refresh_due(self):
        if last_refresh := self.state.get("last_refresh"):
            # last_refresh is stored as naive UTC
            age = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - last_refresh
            if age < datetime.timedelta(hours=8):
                self.logger.info("Skipped: last refresh %s", last_refresh)
                return False
        return True

    @property
    def last_refresh(self):
        return self.state.get("last_refresh")

    def status(self, message: str):
        self.logger.info(message)
        # self.last_status = message

    @abc.abstractmethod
    def run(
        self, conn: db.Connection, force: bool, debug: bool = False
    ) -> Awaitable[ImportStats | None] | ImportStats | None:
        raise NotImplementedError()

    def _create_entries(
        self,
        tx: db.Transaction,
        account_name: str,
        pending: list[Posting],
        confirmed: list[Posting],
        tx_lookup: dict,
    ):
        for p in pending:
            assert p.key
        for p in confirmed:
            assert p.key
        entries = []
        account = tx.query(Account).lookup(name=account_name)
        previous_pending = list(tx.query(Posting).filter_by(account_id=account.id, pending=True))

        # Remove already confirmed transactions from list to be unable to match previous pending postings
        new_confirmed: list[Posting] = []
        existing: list[Posting] = []

        for posting in confirmed:
            if posting.key and (next(iter(tx.query(Posting).filter_by(key=posting.key, pending=False)), None)):
                existing.append(posting)
            else:
                new_confirmed.append(posting)

        new_postings, confirmations, rescinded = self._deduplicate_logic(pending, new_confirmed, previous_pending)
        self.logger.info(
            "%d Previous pending => %d Now Pending %d Rescinded (%d Confirmed)",
            len(previous_pending),
            len(pending),
            len(rescinded),
            len(confirmations),
        )

        self.logger.info(
            "%d Confirmed => %d New + %d Existing",
            len(confirmed),
            len(new_postings),
            len(existing),
        )

        # New postings => AddPostingEntry
        for posting in new_postings:
            entry = data.AddPostingEntry(posting, account_name, tx_lookup.get(posting.key))
            entries.append(entry)

        # Confirmations => UpdatePostingEntry
        for posting, new_posting in confirmations:
            entry = self._update_entry(posting, new_posting, pending=False)
            entries.append(entry)

        # Rescinded => DeletePostingEntry
        for posting in rescinded:
            assert posting.key
            entry = data.DeletePostingEntry(posting.key)
            entries.append(entry)

        return entries

    def _deduplicate_logic(
        self,
        pending: list[Posting],
        confirmed: list[Posting],
        previous_pending: list[Posting],
    ) -> tuple[list[Posting], list[tuple[Posting, Posting]], list[Posting]]:
        pending = [p for p in pending if not p.amount.is_zero()]  # Ignore card checks
        pending_by_key = {p.key: p for p in pending}

        confirmed_by_key = {p.key: [p] for p in confirmed}
        # Loose key could duplicate, so values should be a list
        confirmed_by_loose_key = defaultdict(list[Posting])
        for p in confirmed:
            confirmed_by_loose_key[loose_key(p, 0)].append(p)

        # write_transactions(pending, self.icfg.source, True)
        # write_transactions(confirmed, self.icfg.source, False)

        # Compare previous to current pending transactions
        confirmations: list[tuple[Posting, Posting]] = []
        rescinded = []
        for posting in previous_pending:
            if posting.key in pending_by_key:
                self.logger.debug("Still pending: %s", posting)
                del pending_by_key[posting.key]
                continue

            # No longer pending transactions:
            # - Has it become a confirmed transaction?
            # Well behaved providers will match on key
            # Less well behaved providers may be a loose match
            # Some providers update the transaction date when confirmed, so try loose keys for
            # a few next days to match the posted transaction date. Allowing 2 days to confirm, plus up to 3
            # non-working days, allows up to 5 days offset.
            exact_methods = [("exact", confirmed_by_key, posting.key)]
            loose_methods = [
                (f"loose {days}", confirmed_by_loose_key, loose_key(posting, days)) for days in range(-1, 6)
            ]
            for method, lookup, key in exact_methods + loose_methods:
                if cps := lookup.get(key):
                    cp = cps.pop(0)
                    self.logger.debug(f"Confirmed pending ({method}): %s => confirmed: %s", posting, cp)
                    del confirmed_by_key[cp.key]
                    confirmations.append((posting, cp))
                    break
            else:
                # Previously pending transaction gone
                self.logger.debug("Pending rescinded: %s", posting)
                rescinded.append(posting)

        new_postings = list(pending_by_key.values())
        new_postings.extend(value for values in confirmed_by_key.values() for value in values)
        new_postings.sort(key=lambda t: t.timestamp)
        for p in new_postings:
            self.logger.debug(f"New (pending:%s): %s", p.pending, p)

        return new_postings, confirmations, rescinded

    def _update_entry(self, posting: Posting, new_posting: Posting, pending: bool):
        # Update a Posting
        updates: dict[str, Any] = {"pending": pending}
        if posting.key != new_posting.key:
            updates["key"] = new_posting.key
        if posting.payee != new_posting.payee:
            updates["payee"] = new_posting.payee
        if posting.description != new_posting.description:
            updates["description"] = new_posting.description
        assert posting.key
        entry = data.UpdatePostingEntry(posting.key, updates)
        return entry
