import asyncio
import codecs
import re
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timezone
from decimal import Decimal
from pathlib import Path

from playwright.async_api import Page, Playwright, expect

from .. import config, data, db, models, utils
from . import csv
from .browser import BrowserImporter


class Importer(BrowserImporter):
    async def _run(self, playwright: Playwright, page, tx: db.Transaction, force: bool):
        assert self.icfg.accounts
        playwright.selectors.set_test_id_attribute("ft-id")

        self.logger.info("Opening https://web.freetrade.io/login")
        await page.goto("https://web.freetrade.io/login", wait_until="domcontentloaded")

        # The browser profile may mean we're already logged in, or don't need MFA
        email_input = page.get_by_test_id("email-input")
        account_bar = page.get_by_test_id("account-bar")
        await expect(email_input.or_(account_bar).first).to_be_visible(timeout=30_000)
        if await email_input.is_visible():
            await self._log_in(page)
        else:
            self.logger.info("Already logged in")

        await expect(account_bar).to_be_visible(timeout=10_000)

        self.logger.info("Getting account balances")

        stats = utils.ImportStats()
        for button in await page.get_by_test_id("account-bar").get_by_role("button").all():
            name = await button.text_content()
            if name not in self.icfg.accounts:
                self.logger.warning("Account: %s not configured", name)
                continue
            account_name = self.icfg.accounts[name]

            await button.click()
            text = (await page.get_by_test_id("cash-balance-main-value").text_content()) or ""
            if m := re.search(r"£([-]?[0-9,.]+)", text):
                cash = m.group(1)
                self.logger.debug("%s: Cash balance: %s", name, cash)
                balances = self.state.setdefault("balances", {})
                if cash == balances.get(account_name) and not force:
                    self.logger.info("Skipped: no change in cash balance %s", cash)
                    continue

                balances[account_name] = cash
            else:
                self.logger.error("Couldn't find cash balance:", text)
                continue

            self.logger.info("Opening Activity")
            await page.goto("https://web.freetrade.io/activity", wait_until="domcontentloaded")

            async with page.expect_download() as download_info:
                self.logger.info("Downloading CSV")
                await page.get_by_text("Export CSV").click()
                await page.get_by_text("Export all activity").click()

            download = await download_info.value
            tmpfile = tempfile.NamedTemporaryFile(
                prefix=account_name.replace(":", "_") + "_", suffix=".csv", delete=False
            )
            dest = Path(tmpfile.name)
            await download.save_as(dest)
            self.logger.info(f"Download successful {dest}")

            stats += self._process(tx, dest, account_name)
            dest.unlink()

            await page.goto("https://web.freetrade.io/portfolio", wait_until="domcontentloaded")

        self._save_state(refreshed=True)
        return stats

    async def _log_in(self, page: Page):
        email, password, mfa = await self.get_credentials(mfa=True)
        self.logger.info("Logging in")
        self.logger.info("Entering email")
        await page.get_by_test_id("email-input").fill(email)
        await page.get_by_role("button", name="Continue").click()
        # Password may not be required on an existing session
        password_input = page.get_by_test_id("password-input").locator("visible=true")
        summary = page.get_by_text("Summary").locator("visible=true")

        await expect(password_input.or_(summary).first).to_be_visible()
        if await password_input.is_visible():
            self.logger.info("Entering password")
            await password_input.fill(password)
            self.logger.info("Log In")
            await page.get_by_role("button", name="Log In").click()

        inp = page.get_by_test_id("mfa-code-input").first
        await expect(inp.or_(page.get_by_test_id("account-bar")).first).to_be_visible()
        if not await inp.is_visible():
            return
        self.logger.info("Entering MFA")
        await inp.press_sequentially(mfa)
        # inputs = await page.get_by_test_id("mfa-code-input").all()
        # for inp, digit in zip(inputs, mfa, strict=True):
        #     await inp.fill(digit)
        #     await asyncio.sleep(1)
        await page.get_by_role("button", name="Continue").click()

    def _process(self, tx, filename: Path, account_name: str):
        icfg = config.Importer(
            module="csv",
            source=self.icfg.source,
            account=account_name,
        )
        csv_importer = CSVImporter(self.cfg, icfg)
        return csv_importer.process(tx, filename)


class CSVImporter(csv.Importer):
    """
    Title,Type,Timestamp,Account Currency,Total Amount,Buy / Sell,Ticker,ISIN,Price per Share in Account Currency,Stamp Duty,Quantity,Venue,Order ID,Order Type,Instrument Currency,Total Shares Amount,Price per Share,FX Rate,Base FX Rate,FX Fee (BPS),FX Fee Amount,Dividend Ex Date,Dividend Pay Date,Dividend Eligible Quantity,Dividend Amount Per Share,Dividend Gross Distribution Amount,Dividend Net Distribution Amount,Dividend Withheld Tax Percentage,Dividend Withheld Tax Amount,Stock Split Ex Date,Stock Split Pay Date,Stock Split New ISIN,Stock Split Rate of Share Outturn From,Stock Split Rate of Share Outturn To,Stock Split Maintain Holding of Initial ISIN,Stock Split New Share Quantity,Stock Split Rate of Cash Outturn Amount,Stock Split Rate of Cash Outturn Currency,Stock Split Cash Outturn Received Amount,Stock Split Has Fractional Payout,Stock Split Rate of Fractional Payout Amount,Stock Split Rate of Fractional Payout Currency,Stock Split Fractional Payout Cash Received Amount,Stock Split Fractional Payout Cash Received Currency
    All Country World Dis,ORDER,2025-01-02T10:00:00.000Z,GBP,100.00,BUY,PACW,IE0009HF1MK9,10.00000000,0.00,10.00000000,London Stock Exchange,ORDER0000001,MARKET,GBP,100.00,10.00000000,,,0,,,,,,,,,,,,,,,,,,,,,,,,

    Title=All Country World Dis
    Type=ORDER
    Timestamp=2025-01-02T10:00:00.000Z
    Account Currency=GBP
    Total Amount=100.00
    Buy / Sell=BUY
    Ticker=PACW
    ISIN=IE0009HF1MK9
    Price per Share in Account Currency=10.00000000
    Stamp Duty=0.00
    Quantity=10.00000000
    Venue=London Stock Exchange
    Order ID=ORDER0000001
    Order Type=MARKET
    Instrument Currency=GBP
    Total Shares Amount=100.00
    Price per Share=10.00000000
    """

    def _csv_config(self):
        return config.CSV(
            amount="Total Amount in Account Currency",
            currency="Account Currency",
            date="Timestamp",
            description="Title",
            payee="Ticker",
            transaction="Order ID",
        )

    def _expand_posting(
        self,
        header,
        row,
        posting,
    ):
        type_col = header.required("Type")
        ticker_col = header.required("Ticker")
        isin_col = header.required("ISIN")
        buy_sell_col = header.required("Buy / Sell")
        quantity_col = header.required("Quantity")

        type_ = row[type_col]
        if type_ in ("DIVIDEND", "INTEREST_FROM_CASH"):
            return [posting]

        if type_ != "ORDER":
            raise ValueError(f"Type: {type_}")
        symbol = row[ticker_col] if row[ticker_col] else row[isin_col]
        buy_sell = row[buy_sell_col]
        quantity = row[quantity_col]
        units = Decimal(quantity)
        if units == units.to_integral_value():
            units = units.to_integral_value()

        amount = posting.amount
        if buy_sell == "BUY":
            description = "Purchase"
        elif buy_sell == "SELL":
            description = "Sale"
            units = units.copy_negate()
            amount = amount.copy_negate()
        else:
            raise ValueError("Buy / Sell: %s", buy_sell)

        asset = models.Posting(
            id=None,
            key=None,
            account_id=None,
            timestamp=posting.timestamp,
            payee=symbol,
            description=posting.description,
            amount=units,
            currency=symbol,
            cost_amount=amount,
            cost_currency=posting.currency,
            transaction_id=None,
            source_id=None,
        )
        postings = [
            posting._replace(cost_amount=-amount, amount=-amount, description=description, payee=symbol),
            asset,
        ]
        return postings
