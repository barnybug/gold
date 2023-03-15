import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import logging
from typing import Optional

from pathlib import Path

from gold import utils
from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils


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
            raise ValueError(f"Column {candidates[0]} not found ({self.columns})")
        return ret


def account_from_path(path: Path, root: Path):
    if root == path.parent:
        return ""
    relpath = path.parent.relative_to(root)
    return str(relpath).replace("/", ":")


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    def process(
        self, tx: db.Transaction, path: Path, args: argparse.Namespace, tx_lookup: str
    ):
        importer_config = config.Importer()
        storage = data.Storage(
            self.cfg.data,
        )
        with path.open() as f:
            reader = csv.reader(f)
            header = Header(next(reader))

            account_col = header.optional(["account"], importer_config.account)
            amount_col = header.optional(
                ["amount", "number", "value", "credit"], importer_config.amount
            )
            currency_col = header.optional(["currency"], importer_config.currency)
            cost_amount_col = header.optional(
                ["cost_number"], importer_config.cost_amount
            )
            cost_currency_col = header.optional(
                ["cost_currency"], importer_config.cost_currency
            )
            date_col = header.required(
                ["date", "transactiondate"], importer_config.date
            )
            debit_col = header.optional(["debit"], importer_config.debit)
            description_col = header.required(
                ["description", "details"], importer_config.description
            )
            payee_col = header.optional(["payee"], importer_config.payee)
            txref_col = header.optional(
                ["txref", "transaction", "tx"],
                importer_config.transaction,
            )

            if debit_col is None and amount_col is None:
                raise ValueError("Missing debit/credit/amount column")

            stats = utils.ImportStats()
            postings = []
            keys = set()
            for row in reader:
                if account_col is not None:
                    account_name = row[account_col]
                elif args.account:
                    account_name = args.account
                else:
                    raise ValueError("Missing account")
                account = tx.query(models.Account).lookup(name=account_name)
                date = utils.parse_timestamp(row[date_col])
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

                transaction_id = None
                if txref:
                    transaction_id = tx_lookup.get(txref)
                    if transaction_id is None:  # create transaction
                        transaction = tx.insert(models.Transaction(id=None))
                        tx_lookup[txref] = transaction_id = transaction.id

                posting = models.Posting(
                    id=None,
                    key=None,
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
                created = storage.write(tx, posting, account, keys)
                postings.append(posting)
                stats += utils.ImportStats(
                    1, 1 if created else 0, posting.date, posting.date
                )

            # if not postings:
            #     return ImportStats(0, None, None)
            # tx.bulk_insert(postings)
            return stats

    def run(self, conn: db.Connection, args: argparse.Namespace):
        total_stats = utils.ImportStats()
        tx_lookup = {}

        files = args.source
        for path in files:
            # TODO recurse directories
            print(f"Importing '{path}'... ", end="", flush=True)
            with conn.begin() as tx:
                stats = self.process(tx, Path(path), args, tx_lookup)
            print(stats)
            total_stats += stats
        return total_stats


def create(cfg: config.Config):
    return Importer(cfg)
