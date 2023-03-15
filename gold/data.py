import csv
from dataclasses import dataclass
from decimal import Decimal
import hashlib
from io import TextIOWrapper
from pathlib import Path

from gold import utils

from . import db
from . import models


def account_from_path(path: Path, root: Path):
    if root == path.parent:
        return ""
    relpath = path.parent.relative_to(root)
    return str(relpath).replace("/", ":")


def keygen(date, account_name, amount, currency, keys):
    h = hashlib.new("sha256")
    for s in (date, account_name, amount, currency):
        h.update(str(s).encode("utf-8"))
    key = h.digest()
    while key in keys:
        # make similar entries unique within a file
        h.update(b"\x00")
        key = h.digest()
    keys.add(key)
    # print(date, account_name, amount, currency, h.hexdigest())
    return key


class Handle:
    path: Path
    file: TextIOWrapper
    reader: csv.reader
    writer: csv.writer

    def __init__(self, path):
        self.path = path
        self.open()

    def open(self):
        self.file = self.path.open("a+")  # open read/write, creating if necessary
        self.file.seek(0)
        self.writer = csv.writer(self.file)
        self.reader = csv.reader(self.file)
        header = next(self.reader, None)
        if header:
            assert header == HEADER
        else:
            self.writer.writerow(HEADER)


HEADER = [
    "id",
    "transaction_id",
    "date",
    "payee",
    "description",
    "amount",
    "currency",
    "cost_amount",
    "cost_currency",
    "balance",
    "balance_currency",
]


class Storage:
    def __init__(self, data_path: Path):
        self.data_path = data_path
        self.handles = {}
        self.transactions = set()

    def _get_handle(self, posting: models.Posting, account_name: str) -> csv.writer:
        hkey = (account_name, posting.date.year)
        if hkey not in self.handles:
            filename = f"{posting.date:%Y}.csv"
            path = self.data_path / account_name.replace(":", "/") / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            self.handles[hkey] = Handle(path)
        return self.handles[hkey]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        self.close()

    def write(
        self,
        tx: db.Transaction,
        posting: models.Posting,
        account: models.Account,
        keys: set[bytes],
    ):
        handle = self._get_handle(posting, account.name)
        # Generate key
        key = keygen(posting.date, account.name, posting.amount, posting.currency, keys)
        posting = posting._replace(key=key)

        # Assign an id
        try:
            posting = tx.insert(posting, or_ignore=False)
        except db.DuplicateKeyError:
            return None

        handle.writer.writerow(self._row(posting))
        return posting

    def _row(self, posting):
        return [
            posting.id,
            posting.transaction_id,
            posting.date.strftime("%Y-%m-%d %H:%M:%S"),
            posting.payee,
            posting.description,
            str(posting.amount),
            posting.currency,
            str(posting.cost_amount) if posting.cost_amount else "",
            posting.cost_currency,
            "",
            "",
        ]
        # if tx.running_balance:
        #     row += [
        #         str(tx.running_balance),
        #         tx.running_currency,
        #     ]

    def update(
        self, tx: db.Transaction, posting: models.Posting, account: models.Account
    ):
        assert posting.id is not None

        # rewrite csv
        handle = self._get_handle(posting, account.name)
        tmp_path = handle.path.with_suffix(".csv.tmp")
        with tmp_path.open("w") as fout:
            writer = csv.writer(fout)
            writer.writerow(HEADER)
            for row in handle.reader:
                if row[0] == str(posting.id):
                    writer.writerow(self._row(posting))
                else:
                    writer.writerow(row)
        tmp_path.rename(handle.path)
        handle.open()  # reopen

        # update db
        tx.update(posting)

    def rebuild(self, conn: db.Connection):
        total_stats = utils.ImportStats()
        transactions = set()
        with conn.begin() as tx:
            for path in self.data_path.rglob("*"):
                if path.is_dir():
                    continue

                account_name = account_from_path(path, self.data_path)
                account = tx.query(models.Account).lookup(name=account_name)
                with path.open("r") as f:
                    reader = csv.reader(f)
                    stats = self.process(tx, reader, account, transactions)
                    total_stats += stats
        return total_stats

    def process(
        self,
        tx: db.Transaction,
        reader: csv.reader,
        account: models.Account,
        transactions: set[int],
    ):
        header = next(reader)
        assert header == HEADER

        rows = 0
        postings = []
        keys = set()

        for row in reader:
            (
                id_,
                transaction_id,
                date,
                payee,
                description,
                amount,
                currency,
                cost_amount,
                cost_currency,
                balance,
                balance_currency,
            ) = row
            amount = Decimal(amount)
            cost_amount = Decimal(cost_amount) if cost_amount else None
            cost_currency = cost_currency or None
            date = utils.parse_timestamp(date)
            key = keygen(date, account.name, amount, currency, keys)
            if transaction_id:
                transaction_id = int(transaction_id)
                if transaction_id not in transactions:
                    tx.insert(models.Transaction(id=transaction_id))
                    transactions.add(transaction_id)
            else:
                transaction_id = None

            posting = models.Posting(
                id=int(id_),
                key=key,
                account_id=account.id,
                date=date,
                payee=payee,
                description=description,
                amount=amount,
                currency=currency,
                cost_amount=cost_amount,
                cost_currency=cost_currency,
                transaction_id=transaction_id,
                source_id=None,
            )
            postings.append(posting)
            rows += 1

        if not postings:
            return utils.ImportStats(0, None, None)
        earliest = min(p.date for p in postings)
        latest = max(p.date for p in postings)
        tx.bulk_insert(postings)
        return utils.ImportStats(
            records=rows, created=tx.rowcount, earliest=earliest, latest=latest
        )

    def close(self):
        for h in self.handles.values():
            h.file.close()
