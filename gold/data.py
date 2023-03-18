from dataclasses import dataclass
from datetime import datetime
import hashlib
from pathlib import Path
import pickle
from typing import NamedTuple, Optional

from . import config
from . import db
from . import models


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


class AddPostingEntry(NamedTuple):
    posting: models.Posting
    account: str
    transaction: Optional[str]


class UpdateTransactionEntry(NamedTuple):
    key: bytes
    transaction: str


@dataclass
class Log:
    entries: list
    description: str
    source: dict
    timestamp: datetime

    def apply(self, tx: db.Transaction):
        postings = []
        tx_lookup = {}

        for entry in self.entries:
            if isinstance(entry, AddPostingEntry):
                posting = entry.posting
                # Lookup/create account
                account = tx.query(models.Account).lookup(name=entry.account)

                # Import transactional data
                transaction_id = None
                if entry.transaction:
                    transaction_id = tx_lookup.get(entry.transaction)
                    if transaction_id is None:  # create transaction
                        transaction = tx.insert(models.Transaction(id=None))
                        tx_lookup[entry.transaction] = transaction_id = transaction.id

                posting = posting._replace(
                    account_id=account.id, transaction_id=transaction_id
                )
                if posting.cost_amount is None:
                    posting = posting._replace(
                        cost_amount=posting.amount, cost_currency=posting.currency
                    )
                postings.append(posting)

            elif isinstance(entry, UpdateTransactionEntry):
                # Create transaction
                transaction_id = tx_lookup.get(entry.transaction)
                if transaction_id is None:  # create transaction
                    transaction = tx.insert(models.Transaction(id=None))
                    tx_lookup[entry.transaction] = transaction_id = transaction.id

                posting = tx.query(models.Posting).first(key=entry.key)
                if not posting:
                    raise ValueError(f"Missing posting referenced in transaction")
                posting = posting._replace(transaction_id=transaction_id)
                tx.update(posting, ["transaction_id"])

        if not postings:
            return 0
        tx.bulk_insert(postings, or_ignore=False)
        return tx.rowcount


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
    ):
        # Deduplicate entries
        keys = [
            entry.posting.key for entry in entries if isinstance(entry, AddPostingEntry)
        ]
        # TODO: better db abstraction
        tx.execute(
            f"SELECT key FROM postings WHERE key IN ({db.placeholders(keys)})", keys
        )
        dups = {row[0] for row in tx}
        entries = [
            entry
            for entry in entries
            if not isinstance(entry, AddPostingEntry) or entry.posting.key not in dups
        ]
        if not entries:
            # Don't clog up the journal with empty entries
            return 0

        log = Log(
            entries,
            description=description,
            source=source,
            timestamp=datetime.utcnow(),
        )
        return self.write(log, tx)

    def write(self, log: Log, tx: Optional[db.Transaction] = None):
        rows = None
        # Commit to database, then append to journal
        if tx:
            rows = log.apply(tx)
            tx.commit()

        with self.path.open("ab+") as journal:
            pickle.dump(log, journal, protocol=pickle.HIGHEST_PROTOCOL)

        return rows

    def __iter__(self):
        with self.path.open("rb") as journal:
            while True:
                try:
                    log = pickle.load(journal)
                    yield log
                except EOFError:
                    break
