import asyncio
import logging
import pickle
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from gold import db, utils
from gold.importers import csv

from .. import config, data, models


class Importer:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.logger = logging.getLogger("t212")

    async def run(self, conn: db.Connection, cfg: config.Importer, force: bool):
        self.logger = logging.getLogger(f"t212.{cfg.source}")
        state_path = self.cfg.data / f"trading212.{cfg.source}.state"
        free = await self._request_account_summary(cfg)
        if state_path.exists():
            state = pickle.loads(state_path.read_bytes())  # noqa
            if state["free"] == free:
                self.logger.info("Skipped (No change)")
                return

            time_from = state["time_from"]
        else:
            time_from = datetime.now(UTC) - timedelta(days=365)

        filename, time_to = await self._request_export(cfg, time_from)
        with conn.begin() as tx:
            stats = self._process(tx, cfg, filename)

        state = {"free": free, "time_from": time_to}
        state_path.write_bytes(pickle.dumps(state))
        self.logger.debug("Updated state: %s", state_path)
        return stats

    async def _request_account_summary(self, cfg: config.Importer):
        assert cfg.api_key
        headers = {"Authorization": cfg.api_key}
        async with httpx.AsyncClient() as client:
            # Get account summary to check for changes
            url = "https://live.trading212.com/api/v0/equity/account/cash"
            r = await client.get(url, headers=headers)
        if r.status_code != httpx.codes.OK:
            self.logger.warning("Could not fetch %s", r.text)
            return
        return r.json()["free"]

    async def _request_export(self, cfg: config.Importer, time_from: datetime):
        assert cfg.api_key
        headers = {"Authorization": cfg.api_key}
        self.logger.info("Requesting export...")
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
            tmpfile = tempfile.NamedTemporaryFile(suffix=".csv", delete=False)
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
                    self.logger.debug("Downloading %s", link)
                    resp = await client.get(link)
                    resp.raise_for_status()
                    n = tmpfile.write(resp.read())
                    self.logger.debug("Wrote: %s (%d bytes)", tmpfile.name, n)
                    tmpfile.close()
                    return tmpfile.name, time_to

                elif entry["status"] in ("Cancelled", "Failed"):
                    self.logger.error("Status: %s", entry["status"])
                    raise ValueError()

                await asyncio.sleep(30)  # avoid hitting rate limit

    def _process(self, tx, cfg: config.Importer, filename: str):
        stats = utils.ImportStats()
        csv_importer = CSVImporter(self.cfg)
        stats += csv_importer.process(tx, Path(filename), cfg)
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

        if action in CASH_ACTIONS:
            if action == "Deposit":
                if notes_col := header.optional("Notes"):
                    notes = row[notes_col]
                    if not notes.startswith("Transaction ID:"):
                        posting = posting._replace(description=notes)
            elif action == "Card debit":
                merchant = row[header.required("Merchant name")]
                posting = posting._replace(payee=merchant)
            return super()._create_entries(header, row, posting, account_name, None)

        if action not in SHARE_ACTIONS:
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description} t212 import")

        isin_col = header.required("ISIN")
        name_col = header.required("Name")
        ticker_col = header.required("Ticker")
        units_col = header.required("No. of shares")

        symbol = row[ticker_col] if row[ticker_col] else row[isin_col]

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

        entries = [data.AddPostingEntry(posting, account_name, txref) for posting in postings]
        return entries


def create(cfg: config.Config):
    return Importer(cfg)
