import codecs
import re
import tempfile
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from playwright.async_api import Locator, Playwright, TimeoutError, expect

from gold import utils

from .. import config, data, db, models
from . import csv
from .browser import BrowserImporter


class Importer(BrowserImporter):
    async def _run(self, playwright: Playwright, page, tx: db.Transaction, force: bool):
        assert self.icfg.accounts
        self.logger.info("Opening https://www.fidelity.co.uk")
        await page.goto("https://www.fidelity.co.uk", wait_until="domcontentloaded")

        log_in = page.get_by_text("Log in").locator("visible=true").first
        back_to_accounts = page.get_by_label("Back to account summary").locator("visible=true")

        await expect(log_in.or_(back_to_accounts).first).to_be_visible(timeout=30_000)
        if await log_in.is_visible():
            self.logger.info("Logging in")
            await log_in.click()

            email, password = await self.get_credentials()

            self.logger.info("Entering username")
            await page.get_by_label("Username input").fill(email)
            await page.get_by_label("Next").click()

            self.logger.info("Entering password")
            await page.get_by_label("Password input").fill(password)
            self.logger.info("Log in")
            await page.get_by_role("button", name="Log in").click()

            # Wait for security code
            self.logger.info("Waiting for accounts")
            await page.wait_for_url("https://www.fidelity.co.uk/secure/dashboard/#/inv/summary", timeout=120_000)
        else:
            self.logger.info("Already logged in")
            await back_to_accounts.click()

        for i in range(2):
            # Multiple popups!
            try:
                # Check there's no interstitial popup
                await page.get_by_label("Close", exact=True).click(timeout=2000)
                self.logger.info("Closed popup")
            except TimeoutError:
                pass

        self.logger.info("Navigating to transaction history")
        await page.get_by_role("link", name="Transaction history").click()
        # Accounts drop-down
        await page.locator("css=#ledger-drawer-section").click()

        rows = await page.locator("css=li[data-identifier='Direct']").all()
        stats = utils.ImportStats()

        for row in rows:
            # get span with class "account-id"
            account_id = await row.locator("css=span[class='account-id']").text_content()
            balance = await row.locator("css=span[class='account-bal']").text_content() or ""
            if account_id not in self.icfg.accounts:
                self.logger.warning("Account id: %s not configured", account_id)
                continue
            account_name = self.icfg.accounts[account_id]

            self.logger.debug(f"Account {account_name} ({account_id}) balance {balance}")
            balance = re.sub(r"[£,]", "", balance)

            # check if cash balance has changed
            balances = self.state.setdefault("balances", {})
            if not force and balance == balances.get(account_name):
                self.logger.info(f"{account_name}: Skipped, no change in balance")
                continue

            balances[account_name] = balance

            self.logger.debug("Selecting row")
            await row.click()

            await page.get_by_label("Please select the timeframe").select_option("Last 90 days")

            self.logger.info("Downloading CSV")
            await page.get_by_role(
                "button", name="Available formats to download the transaction history report."
            ).click()
            async with page.expect_download() as download_info:
                await page.get_by_role("link", name="Export as a CSV").click()
            download = await download_info.value
            tmpfile = tempfile.NamedTemporaryFile(
                prefix=account_name.replace(":", "_") + "_", suffix=".csv", delete=False
            )
            dest = Path(tmpfile.name)
            await download.save_as(dest)
            self.logger.info(f"Download successful {dest}")

            # await page.get_by_role("link", name="Clear filters").click()
            # await page.locator("#historic-transactions-table").get_by_role("link", name="Clear filters").click()
            await page.locator("#txt-navigation-layout-view").get_by_role("link", name="Clear filters").click()
            await page.locator("#ledger-drawer-section").click()

            stats += self._process(tx, dest, account_name)
            dest.unlink()

        return stats

    async def _accept_cookies(self, button: Locator):
        # Accepting reloads the page. Wait for that, as until then "Log in" comes and goes.
        try:
            async with button.page.expect_navigation(timeout=5000):
                await super()._accept_cookies(button)
        except TimeoutError:
            pass

    def _process(self, tx, filename: Path, account_name: str):
        icfg = config.Importer(
            module="csv",
            source=self.icfg.source,
            account=account_name,
        )
        csv_importer = CSVImporter(self.cfg, icfg)
        return csv_importer.process(tx, filename)


class CSVImporter(csv.Importer):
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

    def _expand_posting(
        self,
        header,
        row,
        posting,
    ):
        if posting.description in ("Cash Out For Buy", "Cash In From Sale", "Cash In", "Cash Out"):
            return []  # ignored

        if re.match(r"(Cash |Tax Relief)", posting.description):
            return [posting]

        # "Buy", "Buy From Regular Savings Plan", "Buy For Switch", "Sell For Switch"
        if not posting.description.startswith("Buy") and not posting.description.startswith("Sell"):
            raise csv.InvalidFormat(f"Unhandled transaction {posting.description!r} fidelity import")

        investment_name = row[header.required("Investments")]
        symbol = utils.NAME_TO_SYMBOL[investment_name]

        # Quantity is always positive, but Amount is negative for a sale
        units = Decimal(row[header.required("Quantity")]).copy_sign(posting.amount)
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
        return postings
