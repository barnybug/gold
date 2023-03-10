import csv
from decimal import Decimal
import hashlib

from pathlib import Path
from . import config
from . import db

import dateutil.parser


class Importer:
    pass


class CSVImporter(Importer):
    def __init__(self, config: config.Importer):
        self.config = config

    def process(self, path: Path, cu: db.Cursor, account_name: str):
        with path.open() as f:
            reader = csv.reader(f)
            header = next(reader)

            account = db.Account.lookup(cu, account_name)
            date_col = header.index(self.config.date)
            if self.config.payee:
                payee_col = header.index(self.config.payee)
            else:
                payee_col = None
            if self.config.currency:
                currency_col = header.index(self.config.currency)
            else:
                currency_col = None
            description_col = header.index(self.config.description)
            amount_col = header.index(self.config.amount)
            rows = 0
            total = 0
            postings = []
            for row in reader:
                date = dateutil.parser.parse(
                    row[date_col], dayfirst=self.config.dayfirst
                )
                payee = row[payee_col] if payee_col else None
                description = row[description_col]
                amount = Decimal(row[amount_col])
                if currency_col:
                    currency = row[currency_col]
                else:
                    currency = "GBP"
                total += amount
                rows += 1
                h = hashlib.new("sha256")
                for c in row:
                    h.update(c.encode("utf-8"))
                key = h.digest()
                posting = db.Posting(
                    id=None,
                    key=key,
                    account_id=account.id,
                    date=date,
                    payee=payee,
                    description=description,
                    amount=amount,
                    currency=currency,
                )
                postings.append(posting)

            db.Posting.bulk_insert(cu, postings)
            return cu.rowcount
