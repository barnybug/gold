import hashlib
import os
import pickle
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Optional

from rich.pretty import pretty_repr

from . import config, db, models, utils


def hash_key(*args: str) -> bytes:
    h = hashlib.new("sha256")
    for s in args:
        h.update(s.encode("utf-8"))
    return h.digest()


def unique_key():
    return hashlib.new("sha256", uuid.uuid4().bytes).digest()


def keygen(posting: models.Posting, account_name: str, keys: set[bytes]):
    h = hashlib.new("sha256")
    for s in (posting.timestamp, account_name, posting.amount, posting.currency):
        h.update(str(s).encode("utf-8"))
    key = h.digest()
    while key in keys:
        # make similar entries unique within a file
        h.update(b"\x00")
        key = h.digest()
    keys.add(key)
    return key


def generate_keys(postings: list[models.Posting], account: str):
    keys = set()
    for i, posting in enumerate(postings):
        if posting.key is None:
            key = keygen(posting, account, keys)
            postings[i] = posting._replace(key=key)
        keys.add(posting.key)


def dedup_entries(tx: db.Transaction, entries: list):
    # Deduplicate entries
    keys = [key for entry in entries for key in ([entry.posting.key] if isinstance(entry, AddPostingEntry) else [])]
    dups = {row.key for row in tx.query(models.Posting).filter(db.in_("key", keys))}
    entries = [entry for entry in entries if not isinstance(entry, AddPostingEntry) or entry.posting.key not in dups]
    return entries


def round_posting(posting: models.Posting) -> models.Posting:
    """Round money to the penny, leaving units of anything else exact.

    Some costs are calculated from a unit price, so have fractions of a penny. The other side of the
    transaction does not, so wouldn't balance. The journal keeps the original amounts.
    """
    return posting._replace(
        amount=utils.round_money(posting.amount, posting.currency),
        cost_amount=utils.round_money(posting.cost_amount, posting.cost_currency),
    )


class AddPostingEntry(NamedTuple):
    posting: models.Posting
    account: str
    transaction: str | None

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        posting = self.posting
        # Lookup/create account
        account = tx.query(models.Account).lookup(name=self.account)

        # Import transactional data
        transaction_id = None
        if self.transaction:
            transaction_id = tx_lookup.get(self.transaction)
            if transaction_id is None:  # create transaction
                transaction = tx.insert(models.Transaction(id=None))
                tx_lookup[self.transaction] = transaction_id = transaction.id

        posting = posting._replace(account_id=account.id, transaction_id=transaction_id)
        if posting.cost_amount is None:
            posting = posting._replace(cost_amount=posting.amount, cost_currency=posting.currency)
        return round_posting(posting)  # Batched by caller


class UpdateTransactionEntry(NamedTuple):
    key: bytes
    transaction: str

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        posting = tx.query(models.Posting).first(key=self.key)
        if not posting:
            raise ValueError(f"Missing posting {self.key!r} referenced in transaction")

        transaction_id = tx_lookup.get(self.transaction)
        if transaction_id is None:
            if posting.transaction_id is not None:  # reuse transaction
                tx_lookup[self.transaction] = posting.transaction_id
                return 0

            # create transaction
            transaction = tx.insert(models.Transaction(id=None))
            tx_lookup[self.transaction] = transaction_id = transaction.id

        posting = posting._replace(transaction_id=transaction_id)
        return tx.update(posting, ["transaction_id"])


class UpdateAccountEntry(NamedTuple):
    name: str
    updates: dict

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        account = tx.query(models.Account).lookup(name=self.name)
        account = account._replace(**self.updates)
        return tx.update(account, self.updates.keys())


class UpdatePostingEntry(NamedTuple):
    key: bytes
    updates: dict

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        posting = tx.query(models.Posting).one(key=self.key)
        updates = dict(self.updates)
        if "account" in updates:
            name = updates.pop("account")
            account = tx.query(models.Account).lookup(name=name)
            updates["account_id"] = account.id
        posting = round_posting(posting._replace(**updates))
        return tx.update(posting, updates.keys() | {"amount", "cost_amount"})


class DeletePostingEntry(NamedTuple):
    key: bytes

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        posting = tx.query(models.Posting).one(key=self.key)
        return tx.delete(posting)


class AddAssertionEntry(NamedTuple):
    assertion: models.Assertion
    account: str

    def apply(self, tx: db.Transaction, tx_lookup: dict):
        assertion = self.assertion
        account = tx.query(models.Account).lookup(name=self.account)
        amount = utils.round_money(assertion.amount, assertion.currency)
        tx.insert(assertion._replace(account_id=account.id, amount=amount))
        return 1


@dataclass
class Log:
    entries: list
    description: str
    source: dict
    timestamp: datetime

    def apply(self, tx: db.Transaction) -> int:
        # For efficiency, batch postings and bulk insert
        postings = []
        tx_lookup = {}

        rows = 0
        for entry in self.entries:
            result = entry.apply(tx, tx_lookup)
            if isinstance(result, models.Posting):
                postings.append(result)
            else:
                rows += result

        if postings:
            tx.bulk_insert(postings, or_ignore=False)
            rows += tx.rowcount

        return rows

    def __str__(self) -> str:
        detail = [f"\n- {pretty_repr(entry)}" for entry in self.entries]
        return f"{len(self.entries)} entries:" + "".join(detail)


class Journal:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "journal.tx"

    @staticmethod
    def open(cfg: config.Config):
        cfg.data.mkdir(parents=True, exist_ok=True)
        return Journal(cfg.data)

    def log(
        self,
        tx: db.Transaction,
        entries: list,
        description: str,
        source: dict,
    ) -> int:
        log = Log(
            entries,
            description=description,
            source=source,
            timestamp=datetime.utcnow(),
        )
        return self.write(log, tx)

    def write(self, log: Log, tx: db.Transaction | None = None, commit: bool = True) -> int:
        """Apply log to the database and append it to the journal.

        With commit, the database and journal are kept consistent: the journal is
        appended before committing, and if applying, appending or committing fails
        the database changes are rolled back and the journal is truncated back.
        Otherwise uncommitted rows would linger on the (shared) connection and be
        committed later by an unrelated commit, leaving postings not in the journal.
        """
        rows = None
        size = self.path.stat().st_size if self.path.exists() else 0
        try:
            if tx:
                rows = log.apply(tx)
            with self.path.open("ab") as journal:
                pickle.dump(log, journal, protocol=pickle.HIGHEST_PROTOCOL)
                if commit:
                    journal.flush()
                    os.fsync(journal.fileno())
            if tx and commit:
                tx.commit()
        except BaseException:
            if tx and commit:
                tx.rollback()
            self._truncate(size)
            raise

        return rows or 0

    def _truncate(self, size: int):
        if self.path.exists() and self.path.stat().st_size > size:
            with self.path.open("r+b") as journal:
                journal.truncate(size)

    def __iter__(self):
        with self.path.open("rb") as journal:
            while True:
                try:
                    log = pickle.load(journal)  # noqa: S301
                    yield log
                except EOFError:
                    break

    def __len__(self):
        return sum(1 for _ in self)
