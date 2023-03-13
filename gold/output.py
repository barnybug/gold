import csv
import hashlib
from io import TextIOWrapper
from pathlib import Path
from typing import NamedTuple, Optional

from gold import utils

from . import db
from . import models


class Handle(NamedTuple):
    path: Path
    file: TextIOWrapper
    writer: csv.writer


class CSVOutput:
    HEADER = [
        "date",
        "txref",
        "payee",
        "description",
        "amount",
        "currency",
        "balance",
        "balance_currency",
    ]

    def __init__(self, documents, account_name):
        self.documents = documents
        self.account_name = account_name
        self.parent = self.documents / Path(self.account_name.replace(":", "/"))
        self.handles = {}
        self.transactions = set()

    def _get_handle(self, posting: models.Posting) -> csv.writer:
        filename = f"{posting.date:%Y}.csv"
        path = self.parent / filename
        if path not in self.handles:
            path.parent.mkdir(parents=True, exist_ok=True)
            f = path.open("a+")  # open read/write, creating if necessary
            f.seek(0)
            writer = csv.writer(f)
            # read transactions
            reader = csv.reader(f)
            header = next(reader, None)
            if header:
                assert header == self.HEADER
                transaction_col = header.index("txref")
                self.transactions.update(row[transaction_col] for row in reader)
            else:
                writer.writerow(self.HEADER)
            self.handles[path] = Handle(path, f, writer)
        return self.handles[path]

    def write(self, tx: db.Transaction, posting: models.Posting):
        if posting.txref and posting.txref in self.transactions:
            return None
        handle = self._get_handle(posting)
        row = [
            posting.date.strftime("%Y-%m-%d %H:%M:%S"),
            posting.txref,
            posting.payee,
            posting.description,
            str(posting.amount),
            posting.currency,
        ]

        handle.writer.writerow(row)

        h = hashlib.new("sha256")
        for s in (posting.date, self.account_name, posting.amount, posting.currency):
            h.update(str(s).encode("utf-8"))
        key = h.digest()
        source = self._update_source(tx, handle.path)
        return posting._replace(key=key, source_id=source.id)
        # if tx.running_balance:
        #     row += [
        #         str(tx.running_balance),
        #         tx.running_currency,
        #     ]

    def _update_source(self, tx: db.Transaction, path: Path):
        source = tx.query(models.Source).one(filename=str(path))
        sha256 = utils.sha256sum(path)
        if source is None:
            source = tx.insert(
                models.Source(id=None, filename=str(path), sha256=sha256)
            )
        else:
            source = source._replace(sha256=sha256)
            tx.update(source, ["sha256"])
        return source

    def close(self):
        for h in self.handles.values():
            h.file.close()
