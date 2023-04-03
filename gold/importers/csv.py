import argparse
import csv
import logging
from pathlib import Path

from rich import print

from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils


class Header:
    def __init__(self, columns):
        self.columns = columns
        self.lookup = {s.lower(): i for i, s in enumerate(columns)}

    def optional(self, candidates):
        if isinstance(candidates, str):
            candidates = [candidates.lower()]
        for c in candidates:
            if (i := self.lookup.get(c)) is not None:
                logging.debug("Column %d: %r -> %s", i, c, candidates[0])
                return i
        return None

    def required(self, candidates):
        ret = self.optional(candidates)
        if ret is None:
            raise ValueError(f"Column {candidates[0]} not found ({self.columns})")
        return ret


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg

    def process(
        self, tx: db.Transaction, path: Path, args: argparse.Namespace, tx_lookup: str
    ):
        keys = set()
        importer_config = config.Importer()
        journal = data.Journal.open(self.cfg)
        with path.open() as f:
            reader = csv.reader(f)
            header = Header(next(reader))

            account_col = header.optional(importer_config.account or ["account"])
            amount_col = header.optional(
                importer_config.amount or ["amount", "number", "value", "credit"]
            )
            currency_col = header.optional(importer_config.currency or ["currency"])
            cost_amount_col = header.optional(
                importer_config.cost_amount or ["cost_number"]
            )
            cost_currency_col = header.optional(
                importer_config.cost_currency or ["cost_currency"]
            )
            date_col = header.required(
                importer_config.date or ["date", "transactiondate"]
            )
            debit_col = header.optional(importer_config.debit or ["debit"])
            description_col = header.required(
                importer_config.description or ["description", "details"],
            )
            payee_col = header.optional(importer_config.payee or ["payee"])
            txref_col = header.optional(
                importer_config.transaction or ["txref", "transaction", "tx"]
            )

            if debit_col is None and amount_col is None:
                raise ValueError("Missing debit/credit/amount column")

            entries = []
            for row in reader:
                if account_col is not None:
                    account_name = row[account_col]
                elif args.account:
                    account_name = args.account
                else:
                    raise ValueError("Missing account")
                date = utils.parse_timestamp(row[date_col])
                payee = row[payee_col] if payee_col is not None else None
                txref = row[txref_col] if txref_col is not None else None
                description = row[description_col]

                if currency_col is not None:
                    currency = row[currency_col]
                else:
                    currency = "GBP"
                if debit_col is not None and row[debit_col] not in ("", "n/a"):
                    amount, currency = utils.parse_value(row[debit_col], currency)
                    amount = amount.copy_negate()
                else:
                    amount, currency = utils.parse_value(row[amount_col], currency)

                if cost_amount_col is not None:
                    if cost_currency_col is not None:
                        cost_currency = row[cost_currency_col]
                    cost_amount, cost_currency = utils.parse_value(
                        row[cost_amount_col], cost_currency
                    )
                else:
                    cost_amount, cost_currency = amount, currency

                posting = models.Posting(
                    id=None,
                    key=None,
                    account_id=None,
                    timestamp=date,
                    payee=payee,
                    description=description,
                    amount=amount,
                    currency=currency,
                    cost_amount=cost_amount,
                    cost_currency=cost_currency,
                    transaction_id=None,
                    source_id=None,
                )
                results = self._create_entries(
                    header,
                    row,
                    posting,
                    account_name,
                    keys,
                    txref,
                )
                entries.extend(results)

            entries = data.dedup_entries(tx, entries)
            if not entries:
                return utils.ImportStats()

            created = journal.log(
                tx,
                entries,
                description=f"Import of {path}",
                source={"csv": str(path)},
            )
            return utils.ImportStats.postings([e.posting for e in entries], created)

    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        keys,
        txref,
    ):
        return [data.AddPostingEntry(posting, account_name, txref)]

    def run(self, conn: db.Connection, args: argparse.Namespace):
        total_stats = utils.ImportStats()
        tx_lookup = {}

        files = args.source
        for path in files:
            # TODO recurse directories
            print(f"Importing '{path}'... ")
            with conn.begin() as tx:
                stats = self.process(tx, Path(path), args, tx_lookup)
            total_stats += stats
        return total_stats


def create(cfg: config.Config):
    return Importer(cfg)
