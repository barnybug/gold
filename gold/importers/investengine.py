import codecs
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import re
from gold import utils

from gold.importers import csv
from .. import config
from .. import data
from .. import db
from .. import models


# 2025-01-01T10:00,SIPP top up,Done,100,Payment Received,Cash Personal Pension
# 2025-01-01T10:01,SIPP rebate,Processing,25,SIPP rebate,Cash Personal Pension
# 2025-01-02T10:00,Portfolio transfer out,Done,-100,Transfer out to portfolio IP00000001,Cash Personal Pension
# 2025-01-02T10:00,Portfolio transfer in,Done,100,Transfer in from portfolio IP00000002,iShares UK Gilts 0-5yr
# 2025-01-02T11:00,Purchase,Awaiting settlement,-100,Purchase of 20.000000 iShares UK Gilts 0-5yr @ £5.00. External Ref = IO00000001,iShares UK Gilts 0-5yr

class Importer(csv.Importer):
    def _csv_config(self):
        # Date,Type,Status,Total,Description,Portfolio Name
        return config.CSV(
            date="Date",
            description="Type",
            amount="Total",
        )


    def _create_entries(
        self,
        header,
        row,
        posting,
        account_name,
        txref,
    ):
        # Portfolios are flattened into the single account - so ignore transfers between portfolios
        if posting.description in ("Portfolio transfer out", "Portfolio transfer in"):
            return []

        status = row[header.required("Status")]
        extra = row[header.required("Description")]

        if status == "Processing":
            return [] # ignore SIPP rebates until they're done

        if posting.description in ("SIPP top up", "SIPP rebate", "Top up"):
            return super()._create_entries(header, row, posting, account_name, None)

        if posting.description not in ("Purchase", "Sale"):
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description} invest engine import")
        # Sale untested

        # parse full description for units, price, and symbol
        # Purchase of 20.000000 iShares UK Gilts 0-5yr @ £5.00. External Ref = IO00000001
        m = re.search(r"(Purchase|Sale) of ([0-9.]+) ([^@]+) @ £([0-9.]+)\. External Ref = ([\w]+)", extra)
        if not m:
            raise csv.InvalidFormat(f"Failed to parse {extra} invest engine transaction line")

        _, units, investment_name, price, external_ref = m.groups( )

        symbol = {"iShares UK Gilts 0-5yr": "IGL5", "Xtrackers GBP Overnight Rate Swap": "XSTR"}[investment_name]

        units = Decimal(units)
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
            cost_amount=-posting.amount, # amount is negative, so cost should be positive
            cost_currency=posting.currency,
            transaction_id=None,
            source_id=None,
        )
        postings = [
            posting._replace(payee=symbol),
            asset,
        ]
        txref = external_ref

        entries = [data.AddPostingEntry(posting, account_name, txref) for posting in postings]
        return entries


def create(cfg: config.Config):
    return Importer(cfg)
