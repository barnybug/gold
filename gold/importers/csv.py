import argparse
from collections import defaultdict
from datetime import timezone
import csv
import logging
from pathlib import Path
import shutil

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


class MissingColumn(Exception):
    pass


class AccountNotFound(Exception):
    pass


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.logger = logging.getLogger("csv")

    def _open(self, path: Path):
        return path.open()

    def process(
        self, tx: db.Transaction, path: Path, icfg: config.Importer, tx_lookup: dict
    ):
        balances = defaultdict(list)
        account_check = set()
        keys = set()
        journal = data.Journal.open(self.cfg)
        with self._open(path) as f:
            reader = csv.reader(f)
            header = Header(next(reader))
            self.logger.debug("header: %s", header.columns)

            ccfg = config.CSV()
            account_col = header.optional(ccfg.account or ["account"])
            amount_col = header.optional(
                ccfg.amount or ["amount", "number", "value", "credit"]
            )
            currency_col = header.optional(ccfg.currency or ["currency"])
            cost_amount_col = header.optional(ccfg.cost_amount or ["cost_number"])
            cost_currency_col = header.optional(ccfg.cost_currency or ["cost_currency"])
            date_col = header.required(ccfg.date or ["date", "transactiondate"])
            debit_col = header.optional(ccfg.debit or ["debit"])
            description_col = header.required(
                ccfg.description or ["description", "details"],
            )
            payee_col = header.optional(ccfg.payee or ["payee"])
            txref_col = header.optional(
                ccfg.transaction or ["txref", "transaction", "tx"]
            )
            balance_col = header.optional(ccfg.balance or ["balance", "accountbalance"])

            if debit_col is None and amount_col is None:
                raise MissingColumn("debit/credit/amount")

            entries = []
            for row in reader:
                if account_col is not None:
                    account_name = row[account_col]
                elif icfg.account:
                    account_name = icfg.account
                else:
                    raise MissingColumn("account")
                if account_name not in account_check:
                    if not tx.query(models.Account).first(name=account_name):
                        raise AccountNotFound(f"Account doesn't exist: {account_name}")
                    account_check.add(account_name)

                date = utils.parse_timestamp(row[date_col])
                payee = row[payee_col] if payee_col is not None else None
                txref = row[txref_col] if txref_col is not None else None
                description = row[description_col]

                if currency_col is not None:
                    currency = row[currency_col]
                else:
                    currency = self.cfg.default_currency
                if debit_col is not None and row[debit_col] not in ("", "n/a"):
                    amount, currency = utils.parse_value(row[debit_col], currency)
                    amount = amount.copy_negate()
                elif amount_col is not None:
                    amount, currency = utils.parse_value(row[amount_col], currency)
                else:
                    raise MissingColumn("amount")

                if cost_amount_col is not None:
                    if cost_currency_col is not None:
                        cost_currency = row[cost_currency_col]
                    else:
                        cost_currency = self.cfg.default_currency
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

                if balance_col:
                    balance, currency = utils.parse_value(row[balance_col], currency)
                    balances[account_name].append(
                        (
                            date.replace(hour=23, minute=59, second=59).astimezone(
                                timezone.utc
                            ),
                            balance,
                            currency,
                        )
                    )
            self.logger.debug("raw entries: %d", len(entries))

            for account_name, bs in balances.items():
                bs.sort()
                timestamp, amount, currency = bs[-1]
                if not utils.assertion_due(tx, account_name, timestamp):
                    continue
                assertion = models.Assertion(
                    id=None,
                    timestamp=timestamp,
                    account_id=None,
                    amount=amount,
                    currency=currency,
                )
                entry = data.AddAssertionEntry(assertion, account_name)
                entries.append(entry)

            original_entries = entries
            total = len(entries)
            entries = data.dedup_entries(tx, entries)
            self.logger.info(f"{len(entries)} new/{total} entries")

            if icfg.archive and icfg.account:
                postings = [
                    e.posting
                    for e in original_entries
                    if isinstance(e, data.AddPostingEntry)
                ]
                earliest = min(p.timestamp for p in postings)
                latest = max(p.timestamp for p in postings)
                archive_path = (
                    self.cfg.documents
                    / icfg.account.replace(":", "/")
                    / f"{earliest:%Y-%m-%d}⁠–{latest:%Y-%m-%d}.csv"
                )
                archive_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(path, archive_path)
                self.logger.info("Archived %s->%s", path, archive_path)

            if not entries:
                return utils.ImportStats()

            created = journal.log(
                tx,
                entries,
                description=f"Import of {path}",
                source={"csv": str(path)},
            )
            postings = [
                e.posting for e in entries if isinstance(e, data.AddPostingEntry)
            ]
            return utils.ImportStats.postings(postings, created)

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

    def run(self, conn: db.Connection, cfg: config.Importer):
        total_stats = utils.ImportStats()
        tx_lookup = {}

        source = Path(cfg.source).expanduser()
        for path in source.parent.glob(source.name):
            self.logger.info(f"Importing '%s'", path)
            with conn.begin() as tx:
                stats = self.process(tx, path, cfg, tx_lookup)
            total_stats += stats
        return total_stats


def create(cfg: config.Config):
    return Importer(cfg)
