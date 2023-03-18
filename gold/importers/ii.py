from decimal import Decimal
from .. import config
from gold.importers import csv
from .. import data
from .. import models


class Importer(csv.Importer):
    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        keys,
        txref,
    ):
        symbol_col = header.required([], "Symbol")
        sedol_col = header.required([], "Sedol")
        ref_col = header.required([], "Reference")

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
