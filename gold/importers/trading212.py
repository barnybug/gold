import asyncio
import logging
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from gold import db, utils
from gold.importers import csv

from .. import config, data, models
from ..importers import Importer as BaseImporter


class Importer(BaseImporter):
    async def run(self, conn: db.Connection, force: bool, debug: bool = False):
        if not force and not self.refresh_due():
            return None

        self.logger.info("Requesting account summary")
        free = await self._request_account_summary()
        if force:
            time_from = datetime.now(UTC) - timedelta(days=7)  # catch delayed card transactions
        elif self.state:
            if self.state["free"] == free and not force:
                self.logger.info("Skipped: no change in balance")
                self._save_state(refreshed=True)
                return None

            time_from = self.state["time_from"]
        else:
            time_from = datetime.now(UTC) - timedelta(days=365)

        filename, time_to = await self._request_export(time_from)
        if filename:
            with conn.begin() as tx:
                stats = self._process(tx, filename)
            self.state.update({"free": free, "time_from": time_to})
            self._save_state(refreshed=True)
        else:
            stats = utils.ImportStats()

        self.logger.info("Success: %s", stats)
        return stats

    async def _request_account_summary(self):
        assert self.icfg.api_key
        headers = {"Authorization": self.icfg.api_key}
        async with httpx.AsyncClient() as client:
            # Get account summary to check for changes
            url = "https://live.trading212.com/api/v0/equity/account/cash"
            r = await client.get(url, headers=headers)
        if r.status_code != httpx.codes.OK:
            self.logger.warning("Could not fetch %s", r.text)
            return
        return r.json()["free"]

    async def _request_export(self, time_from: datetime):
        assert self.icfg.api_key
        assert self.icfg.account
        headers = {"Authorization": self.icfg.api_key}
        self.logger.info(f"Requesting export from {time_from:%Y-%m-%d}...")
        time_to = datetime.now(UTC)
        url = "https://live.trading212.com/api/v0/history/exports"
        payload = {
            "dataIncluded": {
                "includeDividends": True,
                "includeInterest": True,
                "includeOrders": True,
                "includeTransactions": True,
            },
            "timeFrom": time_from.isoformat(),
            "timeTo": time_to.isoformat(),
        }
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            reportId = resp.json()["reportId"]

            await asyncio.sleep(1)
            tmpfile = tempfile.NamedTemporaryFile(
                prefix=self.icfg.account.replace(":", "_") + "_", suffix=".csv", delete=False
            )
            while True:
                self.logger.debug(".")
                resp = await client.get(url, headers=headers)
                if resp.status_code == 429:
                    await asyncio.sleep(30)
                    continue

                resp.raise_for_status()

                entry = next(record for record in resp.json() if record["reportId"] == reportId)
                if entry["status"] == "Finished":
                    link = entry["downloadLink"]
                    self.logger.debug("Download link: %s", link)
                    self.logger.info("Downloading export")
                    resp = await client.get(link)
                    resp.raise_for_status()
                    n_bytes = tmpfile.write(resp.read())
                    self.logger.debug("Wrote: %s (%d bytes)", tmpfile.name, n_bytes)
                    tmpfile.close()
                    if n_bytes == 0:
                        self.logger.warning("Empty download file")
                        return None, None
                    return tmpfile.name, time_to

                elif entry["status"] in ("Cancelled", "Failed"):
                    self.logger.error("Status: %s", entry["status"])
                    raise ValueError()

                await asyncio.sleep(30)  # avoid hitting rate limit

    def _process(self, tx, filename: str):
        stats = utils.ImportStats()
        csv_importer = CSVImporter(self.cfg, self.icfg)
        stats += csv_importer.process(tx, Path(filename))
        return stats


CASH_ACTIONS = (
    "Card debit",
    "Deposit",
    "Interest on cash",
    "Dividend (Dividend)",
    "Spending cashback",
    "Withdrawal",
)
SHARE_ACTIONS = (
    "Market buy",
    "Limit buy",
    "Stop buy",
    "Stop limit buy",
    "Market sell",
    "Limit sell",
    "Stop sell",
    "Stop limit sell",
    "Transfer in",
    "Transfer out",
)


class CSVImporter(csv.Importer):
    """
    Examples:

    Action,Time,ISIN,Ticker,Name,Notes,ID,Quantity,Price / share,Currency (Price / share),Exchange rate,Currency (Result),Total,Currency (Total),Merchant name,Merchant category
    Market buy,2025-07-14 07:04:26.23,LU1230136894,CSH2,"Amundi Smart Overnight Return GBP Hedged (Acc)",,EOF35650132809,0.0118830100,119330.0000000000,GBX,100.00000000,"GBP",14.18,"GBP",,
    Deposit,2025-07-26 08:18:02.985,,,,"Transaction ID: a922d9b3-1881-4974-9789-8ae03108b8c6",8a781de7-a715-4866-b1e0-bf0411ff68bd,,,,,,500.00,"GBP",,
    Card debit,2025-07-26 12:06:10,,,,,fdcf0248-1812-4d1c-b486-6d93eeb1e68e,,,,,,-4.19,"GBP","HMSHost Eurotunnel","RESTAURANTS"

    Action,Time,ISIN,Ticker,Name,ID,No. of shares,Price / share,Currency (Price / share),Exchange rate,Currency (Result),Total,Currency (Total)
    Market buy,2025-08-04 07:00:53.913,LU1230136894,CSH2,"Amundi Smart Overnight Return GBP Hedged (Acc)",EOF36700111185,0.0015623600,119690.0000000000,GBX,100.00000000,"GBP",1.87,"GBP"⏎                                                                         ~
    """

    def _csv_config(self):
        return config.CSV(
            amount="total",
            currency="currency (total)",
            date="time (utc)",
            description="action",
            key="id",
            transaction="id",
        )

    def _expand_posting(
        self,
        header,
        row,
        posting,
    ):
        action = row[header.required("Action")]

        if action in CASH_ACTIONS:
            if action == "Deposit":
                if notes_col := header.optional("Notes"):
                    notes = row[notes_col]
                    if not notes.startswith("Transaction ID:"):
                        posting = posting._replace(description=notes)
            elif action == "Card debit":
                merchant = row[header.required("Merchant name")]
                merchant_category = row[header.required("Merchant category")].title()
                description = f"{posting.description} {merchant_category}"
                posting = posting._replace(payee=merchant, description=description)
            return [posting]

        if action not in SHARE_ACTIONS:
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description} t212 import")

        isin_col = header.required("ISIN")
        name_col = header.required("Name")
        ticker_col = header.required("Ticker")
        # Seen either used...
        quantity_col = header.optional("Quantity")
        units_col = header.optional("No. of shares")
        if quantity_col is None and units_col is None:
            raise ValueError(f"Neither columns 'Quantity' or 'No. of shares' not found")
        if quantity_col is not None and units_col is not None:
            raise ValueError(f"Both columns 'Quantity' and 'No. of shares' found")
        if units_col is None:
            units_col = quantity_col

        symbol = row[ticker_col] if row[ticker_col] else row[isin_col]

        amount = posting.amount
        units = Decimal(row[units_col])

        if action in ("Market buy", "Limit buy", "Transfer in"):
            amount = -amount
        else:
            units = -units

        if action in ("Transfer in", "Transfer out"):
            # Single sided
            asset = models.Posting(
                id=None,
                key=posting.key,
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

        return postings
