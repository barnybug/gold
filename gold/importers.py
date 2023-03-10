import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
from typing import Optional

from pathlib import Path
from . import config
from . import db
from . import models

import dateutil.parser


class Importer:
    pass


@dataclass
class ImportStats:
    records: int = 0
    earliest: Optional[datetime] = None
    latest: Optional[datetime] = None

    def __add__(self, b) -> "ImportStats":
        if b.earliest is None or b.latest is None:
            return self
        if self.earliest is None or self.latest is None:
            return b
        return ImportStats(self.records+b.records, min(self.earliest, b.earliest), max(self.latest, b.latest)) 
    
    def __str__(self) -> str:
        if self.records == 0:
            return "0 records"
        return f"{self.records} records ({self.earliest:%Y/%m/%d}-{self.latest:%Y/%m/%d})"


def parse_value(s: str, currency: str):
    if s.startswith("£"):
        currency = "GBP"
        s = s[1:]
    elif s.startswith("$"):
        currency = "USD"
        s = s[1:]
    elif s.startswith("€"):
        currency = "EUR"
        s = s[1:]

    s = s.replace(",", "")    
    return Decimal(s), currency
    

class CSVImporter(Importer):
    def __init__(self, config: config.Importer):
        self.config = config

    def process(self, path: Path, tx: db.Transaction, account_name: str):
        with path.open() as f:
            reader = csv.reader(f)
            header = next(reader)

            account_col = header.index(self.config.account) if self.config.account else None
            amount_col = header.index(self.config.amount) if self.config.amount else None
            currency_col = header.index(self.config.currency) if self.config.currency else None
            date_col = header.index(self.config.date)
            debit_col = header.index(self.config.debit) if self.config.debit else None
            description_col = header.index(self.config.description)
            payee_col = header.index(self.config.payee) if self.config.payee else None

            rows = 0
            total = 0
            postings = []
            keys = set()
            for row in reader:
                an = account_name
                if account_col:
                    an += ":" + row[account_col]
                account = tx.query(models.Account).lookup(name=an)
                date = dateutil.parser.parse(
                    row[date_col], dayfirst=self.config.dayfirst
                )
                payee = row[payee_col] if payee_col else None
                description = row[description_col]

                if currency_col:
                    currency = row[currency_col]
                else:
                    currency = "GBP"
                if debit_col and row[debit_col] not in ("", "n/a"):
                    amount, currency = parse_value(row[debit_col], currency)
                    amount = amount.copy_negate()
                else:
                    amount, currency = parse_value(row[amount_col], currency)

                total += amount
                rows += 1
                h = hashlib.new("sha256")
                for i, c in enumerate(row):
                    if i == account_col: # allow account to be changed
                        continue
                    h.update(c.encode("utf-8"))
                key = h.digest()
                while key in keys:
                    # simple approach to making non-duplicate matching entries unique within a file
                    h.update(b'\x00')
                    key = h.digest()
                keys.add(key)
                posting = models.Posting(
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

            if not postings:
                return ImportStats(0, None, None)
            earliest = min(p.date for p in postings)
            latest = max(p.date for p in postings)
            tx.bulk_insert(postings)
            return ImportStats(records=tx.rowcount, earliest=earliest, latest=latest)
