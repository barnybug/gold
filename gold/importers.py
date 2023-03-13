import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import logging
from typing import Optional

from pathlib import Path

from gold import utils
from . import config
from . import db
from . import models

import dateutil.parser


class Importer:
    pass


@dataclass
class ImportStats:
    records: int = 0
    created: int = 0
    earliest: Optional[datetime] = None
    latest: Optional[datetime] = None

    def __add__(self, b) -> "ImportStats":
        if b.earliest is None or b.latest is None:
            return self
        if self.earliest is None or self.latest is None:
            return b
        return ImportStats(
            self.records + b.records,
            self.created + b.created,
            min(self.earliest, b.earliest),
            max(self.latest, b.latest),
        )

    def __str__(self) -> str:
        if self.records == 0:
            return "0 records"
        return f"{self.created}/{self.records} records ({self.earliest:%Y/%m/%d}-{self.latest:%Y/%m/%d})"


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


class Header:
    def __init__(self, columns):
        self.columns = columns
        self.lookup = {s.lower(): i for i, s in enumerate(columns)}

    def optional(self, candidates, default):
        if default:
            candidates = [default.lower()]
        for c in candidates:
            if (i := self.lookup.get(c)) is not None:
                logging.debug("Column %d: %r -> %s", i, c, candidates[0])
                return i
        return None

    def required(self, candidates, default):
        ret = self.optional(candidates, default)
        if ret is None:
            raise ValueError(f"Column {candidates[0]} not found ({self.header})")
        return ret


FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y%m%d", "%d/%m/%Y"]


def parse_timestamp(s: str):
    for format in FORMATS:
        try:
            return datetime.strptime(s, format)
        except ValueError:
            pass

    raise ValueError("Unparseable timestamp: %r", s)


class CSVImporter(Importer):
    def __init__(self, config: config.Importer):
        self.config = config

    def process(
        self, path: Path, tx: db.Transaction, base_account: str, tx_lookup: dict
    ):
        sha256 = utils.sha256sum(path)
        source = tx.query(models.Source).one(filename=str(path))
        if source is None:
            source = tx.insert(
                models.Source(id=None, filename=str(path), sha256=sha256)
            )
        elif sha256 == source.sha256:
            return ImportStats()

        with path.open() as f:
            reader = csv.reader(f)
            header = Header(next(reader))

            account_col = header.optional(["account"], self.config.account)
            amount_col = header.optional(
                ["amount", "number", "value", "credit"], self.config.amount
            )
            currency_col = header.optional(["currency"], self.config.currency)
            cost_amount_col = header.optional(["cost_number"], self.config.cost_amount)
            cost_currency_col = header.optional(
                ["cost_currency"], self.config.cost_currency
            )
            date_col = header.required(["date", "transactiondate"], self.config.date)
            debit_col = header.optional(["debit"], self.config.debit)
            description_col = header.required(
                ["description", "details"], self.config.description
            )
            payee_col = header.optional(["payee"], self.config.payee)
            txref_col = header.optional(
                ["txref", "transaction", "tx"],
                self.config.transaction,
            )

            rows = 0
            postings = []
            keys = set()
            for row in reader:
                if account_col is not None:
                    account_name = row[account_col]
                    if base_account and not account_name.startswith(base_account):
                        account_name = "%s:%s" % (base_account, account_name)
                elif base_account:
                    account_name = base_account
                else:
                    raise ValueError("Missing account")
                account = tx.query(models.Account).lookup(name=account_name)
                date = parse_timestamp(row[date_col])
                payee = row[payee_col] if payee_col is not None else None
                txref = row[txref_col] if txref_col is not None else None
                description = row[description_col]

                if currency_col is not None:
                    currency = row[currency_col]
                else:
                    currency = "GBP"
                if debit_col is not None and row[debit_col] not in ("", "n/a"):
                    amount, currency = parse_value(row[debit_col], currency)
                    amount = amount.copy_negate()
                else:
                    amount, currency = parse_value(row[amount_col], currency)

                if cost_amount_col is not None:
                    if cost_currency_col is not None:
                        cost_currency = row[cost_currency_col]
                    cost_amount, cost_currency = parse_value(
                        row[cost_amount_col], cost_currency
                    )
                else:
                    cost_amount, cost_currency = None, None

                h = hashlib.new("sha256")
                for s in (date, account_name, amount, currency):
                    h.update(str(s).encode("utf-8"))
                key = h.digest()
                while key in keys:
                    # make similar entries unique within a file
                    h.update(b"\x00")
                    key = h.digest()
                keys.add(key)

                transaction_id = None
                if txref:
                    transaction_id = tx_lookup.get(txref)
                    if transaction_id is None:  # create transaction
                        transaction = tx.insert(models.Transaction(id=None))
                        tx_lookup[txref] = transaction_id = transaction.id

                posting = models.Posting(
                    id=None,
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
                    txref=txref,
                    source_id=source.id,
                )
                postings.append(posting)
                rows += 1

            # update sha on source
            tx.update(source._replace(sha256=sha256), ["sha256"])

            if not postings:
                return ImportStats(0, None, None)
            earliest = min(p.date for p in postings)
            latest = max(p.date for p in postings)
            tx.bulk_insert(postings)
            return ImportStats(
                records=rows, created=tx.rowcount, earliest=earliest, latest=latest
            )
