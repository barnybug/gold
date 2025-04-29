import codecs
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from gold import utils
from gold.importers import csv

from .. import config, data, db, models


class Importer(csv.Importer):
    def _csv_config(self):
        # Order date,Completion date,Transaction type,Investments,Product Wrapper,Account Number,Source investment,
        # Amount,Quantity,Price per unit,Reference Number,Status,
        return config.CSV(
            amount="Amount",
            date="Order date",
            description="Transaction type",
            key="Reference Number",
            transaction="Reference Number",
            skiprows=7,
        )

    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        txref,
    ):
        if posting.description in ("Cash Out For Buy", "Cash In From Sale", "Cash In", "Cash Out"):
            return []  # ignored

        if re.match(r"(Cash |Tax Relief)", posting.description):
            return super()._create_entries(header, row, posting, account_name, None)

        # "Buy", "Buy From Regular Savings Plan", "Buy For Switch", "Sell For Switch"
        if not posting.description.startswith("Buy") and not posting.description.startswith("Sell"):
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description!r} fidelity import")

        investment_name = row[header.required("Investments")]
        symbol = {"Fidelity Cash Fund W - ACC": "BD1RHT8", "HSBC FTSE All World Index Fund C Acc": "BMJJJF9"}[
            investment_name
        ]

        units = Decimal(row[header.required("Quantity")])
        # Pair: asset + cash
        asset = models.Posting(
            id=None,
            key=None,
            account_id=None,
            timestamp=posting.timestamp,
            payee=symbol,
            description=investment_name,
            amount=units,
            currency=symbol,
            cost_amount=posting.amount,
            cost_currency=posting.currency,
            transaction_id=None,
            source_id=None,
        )
        postings = [
            posting._replace(amount=-posting.amount, cost_amount=-posting.amount, payee=symbol),
            asset,
        ]

        entries = [data.AddPostingEntry(posting, account_name, txref) for posting in postings]
        return entries


def create(cfg: config.Config):
    return Importer(cfg)
