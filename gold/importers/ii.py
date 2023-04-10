import codecs
from decimal import Decimal
from pathlib import Path

from gold.importers import csv
from .. import config
from .. import data
from .. import models


class StripBOM(codecs.StreamReader):
    def decode(self, input: bytes, errors: str = "strict") -> tuple[str, int]:
        stripped = input.replace(codecs.BOM_UTF8, b"")
        m = len(input) - len(stripped)
        s, n = codecs.utf_8_decode(stripped, errors)
        return s, n + m


class Importer(csv.Importer):
    def _open(self, path: Path):
        # II exports have a load of junk BOM markers throughout the file, so strip these out when reading.
        return StripBOM(path.open("rb"))

    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        keys,
        txref,
    ):
        symbol_col = header.required("Symbol")
        sedol_col = header.required("Sedol")
        ref_col = header.required("Reference")

        symbol = (
            row[symbol_col]
            if row[symbol_col] != "n/a"
            else row[sedol_col]
            if row[sedol_col] != "n/a"
            else None
        )
        if "S Date " not in posting.description or not symbol:
            # process as default
            if symbol:
                posting = posting._replace(payee=symbol)
            if posting.description.startswith("GROSS INTEREST"):
                posting = posting._replace(payee="ii", description="Gross Interest")
            return super()._create_entries(
                header, row, posting, account_name, keys, txref
            )

        first = posting.description.split()[0]
        units = Decimal(first)
        postings = [
            posting,
            models.Posting(
                id=None,
                key=None,
                account_id=None,
                timestamp=posting.timestamp,
                payee=symbol,
                description="Purchase",
                amount=units,
                currency=symbol,
                cost_amount=-posting.amount,
                cost_currency=posting.currency,
                transaction_id=None,
                source_id=None,
            ),
        ]
        txref = row[ref_col]

        entries = []
        for posting in postings:
            entries.append(data.AddPostingEntry(posting, account_name, txref))

        return entries


def create(cfg: config.Config):
    return Importer(cfg)
