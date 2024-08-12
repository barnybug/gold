from decimal import Decimal

from gold.importers import csv
from .. import config
from .. import data
from .. import models


class Importer(csv.Importer):
    def _csv_config(self):
        return config.CSV(
            amount="total",
            currency="currency (total)",
            date="time",
            description="action",
            key="id",
            transaction="id",
        )

    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        txref,
    ):
        action = row[header.required("Action")]

        if action in ("Deposit", "Interest on cash", "Dividend (Dividend)"):
            notes = row[header.required("Notes")]
            if action == "Deposit" and not notes.startswith("Transaction ID:"):
                posting = posting._replace(description=notes)
            return super()._create_entries(header, row, posting, account_name, txref)

        isin_col = header.required("ISIN")
        name_col = header.required("Name")
        ticker_col = header.required("Ticker")
        units_col = header.required("No. of shares")

        symbol = row[ticker_col] if row[ticker_col] else row[isin_col]

        if action not in ("Market buy", "Market sell", "Transfer in", "Transfer out"):
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description} t212 import")

        amount = posting.amount
        units = Decimal(row[units_col])

        if action in ("Market buy", "Transfer in"):
            amount = -amount
        else:
            units = -units

        if action in ("Transfer in", "Transfer out"):
            # Single sided
            asset = models.Posting(
                id=None,
                key=None,
                account_id=None,
                timestamp=posting.timestamp,
                payee=symbol,
                description=action,
                amount=units,
                currency=symbol,
                cost_amount=units,
                cost_currency=symbol,
                transaction_id=None,
                source_id=None,
            )
            postings = [asset]
        else:
            # Double sided
            asset = models.Posting(
                id=None,
                key=None,
                account_id=None,
                timestamp=posting.timestamp,
                payee=symbol,
                description=row[name_col],
                amount=units,
                currency=symbol,
                cost_amount=-amount,
                cost_currency=posting.currency,
                transaction_id=None,
                source_id=None,
            )
            postings = [
                posting._replace(cost_amount=amount, amount=amount, payee=symbol),
                asset,
            ]

        entries = [data.AddPostingEntry(posting, account_name, txref) for posting in postings]
        return entries


def create(cfg: config.Config):
    return Importer(cfg)
