import codecs
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from gold import utils

from gold.importers import csv
from .. import config
from .. import data
from .. import db
from .. import models


class StripBOM(codecs.StreamReader):
    def decode(self, input: bytes, errors: str = "strict") -> tuple[str, int]:
        stripped = input.replace(codecs.BOM_UTF8, b"")
        m = len(input) - len(stripped)
        s, n = codecs.utf_8_decode(stripped, errors)
        return s, n + m


class Importer(csv.Importer):
    def _csv_config(self):
        return config.CSV(
            amount="credit",
            currency="currency (total)",
            date="date",
            debit="debit",
            description="description",
            transaction="reference",
        )

    def _open(self, path: Path):
        # II exports have a load of junk BOM markers throughout the file, so strip these out when reading.
        return StripBOM(path.open("rb"))

    def _dispatch(
        self,
        tx: db.Transaction,
        path: Path,
        header: csv.Header,
        reader: Iterator,
        icfg: config.Importer,
    ):
        if "Settlement Date" in header.columns:
            return super()._dispatch(tx, path, header, reader, icfg)
        elif "Price" in header.columns:
            stats = self._process_balance(tx, path, header, reader, icfg)
            timestamp = datetime.fromtimestamp(path.stat().st_ctime, timezone.utc)
            archive_name = f"balances-{timestamp:%Y-%m-%d}.csv"
            self._archive(path, icfg, archive_name)
            return stats
        else:
            raise csv.InvalidFormat(f"Not valid ii csv import (columns: {header.columns})")

    def _process_balance(
        self,
        tx: db.Transaction,
        path: Path,
        header: csv.Header,
        reader: Iterator,
        icfg: config.Importer,
    ):
        journal = data.Journal.open(self.cfg)
        symbol_col = header.required("Symbol")
        qty_col = header.required("Qty")

        entries = []
        timestamp = datetime.fromtimestamp(path.stat().st_ctime, timezone.utc).replace(microsecond=0)
        assert icfg.account

        for row in reader:
            currency = row[symbol_col]
            if currency == "Total":
                continue
            qty = Decimal(row[qty_col])
            assertion = models.Assertion(
                id=None,
                timestamp=timestamp,
                account_id=None,
                amount=qty,
                currency=currency,
            )
            entry = data.AddAssertionEntry(assertion, icfg.account)
            entries.append(entry)

        self.logger.info("%d balance assertions", len(entries))
        journal.log(
            tx,
            entries,
            description=f"Import of balances {path}",
            source={"csv": str(path)},
        )
        return utils.ImportStats()

    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        txref,
    ):
        symbol_col = header.required("Symbol")
        sedol_col = header.required("Sedol")

        symbol = row[symbol_col] if row[symbol_col] != "n/a" else row[sedol_col] if row[sedol_col] != "n/a" else None
        if "S Date " not in posting.description or not symbol:
            # process as default
            if symbol:
                posting = posting._replace(payee=symbol)
            if posting.description.startswith("GROSS INTEREST"):
                posting = posting._replace(payee="ii", description="Gross Interest")
            return super()._create_entries(header, row, posting, account_name, txref)

        first = posting.description.split()[0]
        description = "Purchase" if posting.amount < 0 else "Sale"
        units = Decimal(first)
        if posting.amount > 0:
            units = units.copy_negate()
        postings = [
            posting,
            models.Posting(
                id=None,
                key=None,
                account_id=None,
                timestamp=posting.timestamp,
                payee=symbol,
                description=description,
                amount=units,
                currency=symbol,
                cost_amount=-posting.amount,
                cost_currency=posting.currency,
                transaction_id=None,
                source_id=None,
            ),
        ]

        entries = []
        for posting in postings:
            entries.append(data.AddPostingEntry(posting, account_name, txref))

        return entries


def create(cfg: config.Config):
    return Importer(cfg)
