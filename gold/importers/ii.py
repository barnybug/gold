import codecs
import re
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime, timezone
from decimal import Decimal
from pathlib import Path

from playwright.async_api import Playwright, TimeoutError, expect

from .. import config, data, db, models, utils
from . import csv
from .browser import BrowserImporter


class StripBOM(codecs.StreamReader):
    def decode(self, input: bytes, errors: str = "strict") -> tuple[str, int]:
        stripped = input.replace(codecs.BOM_UTF8, b"")
        m = len(input) - len(stripped)
        s, n = codecs.utf_8_decode(stripped, errors)
        return s, n + m


class Importer(BrowserImporter):
    async def _run(self, playwright: Playwright, page, tx: db.Transaction, force: bool):
        assert self.icfg.accounts
        self.logger.info("Opening https://www.ii.co.uk/login")
        await page.goto("https://www.ii.co.uk/login", wait_until="domcontentloaded")

        self.logger.info("Logging in")
        # await page.get_by_role("button", name="Log in", exact=True).click()
        # await page.get_by_role("link", name="Log in", exact=True).click()
        # await page.get_by_role("link", name="Log in to your ii account").click()

        email, password = await self.get_credentials()

        self.logger.info("Entering email")
        # fill() alone sets the value without any key presses, which ii's bot check can see
        email_input = page.get_by_role("textbox", name="email")
        await email_input.click()
        await email_input.clear()
        await email_input.press_sequentially(email, delay=60)
        if await email_input.input_value() != email:
            await email_input.fill(email)
        # <span> seems to intercept the checkbox, so avoiding for now.
        # await page.get_by_label("Remember me").check()
        # await page.get_by_role("checkbox", name="rememberMe").check()
        await page.get_by_role("button", name="Continue").click()

        # Password may not be required on an existing session
        password_input = page.get_by_role("textbox", name="Password").locator("visible=true")
        summary = page.get_by_text("Summary").locator("visible=true")

        await expect(password_input.or_(summary).first).to_be_visible()
        if await password_input.is_visible():
            self.logger.info("Entering password")
            # Don't type this: the page moves focus to the username as it loads, and key presses would follow it there
            await password_input.fill(password)
            self.logger.info("Log In")
            await page.get_by_role("button", name="Log In").click()

        if "mfa-sms-challenge" in page.url:
            self.logger.info("You need to provide MFA SMS code")
            # await page.get_by_label("Remember this device for 30 days").click(force=True)
            # code = input("Enter the 6-digit code: ")
            # self.logger.debug("Entering code")
            # await page.get_by_label("Enter the 6-digit code").fill(code)
            # await page.get_by_role("button", name="Continue").click()

        try:
            # Check there's no interstitial popup
            await page.get_by_text("Remind me later").click(timeout=1000)
            self.logger.info("Remind me later clicked")
        except TimeoutError:
            pass

        stats = utils.ImportStats()
        for i in range(3):
            self.logger.info("Waiting for accounts")
            await page.wait_for_selector("div[data-id='portfolioAccountRow']", state="visible", timeout=120_000)
            rows = await page.locator("css=div[data-id='portfolioAccountRow']").all()
            if i >= len(rows):
                break

            row = rows[i]
            title = await row.locator("css=a").first.get_attribute("aria-label")
            assert title
            if m := re.search(r"account: (ISA|Trading|SIPP)", title):
                identifier = m.group(1)
                account_name = self.icfg.accounts[identifier]
                self.logger.debug(f"Account: {account_name}")
            else:
                self.logger.warning(f"Title not understood: {title}")
                continue

            # check if cash balance has changed
            text = (await row.text_content()) or ""
            if m := re.search(r"Cash(£[-]?[0-9,.]+)", text):
                cash = m.group(1)
                self.logger.debug("Cash balance: %s", cash)
                balances = self.state.setdefault("balances", {})
                if cash == balances.get(account_name) and not force:
                    self.logger.info("Skipped: no change in cash balance %s", cash)
                    continue

                balances[account_name] = cash
            else:
                self.logger.error("Couldn't find cash balance:", text)
                continue

            self.logger.debug(f"Selecting row {i}")
            await row.click()

            self.logger.info("Navigating to Transaction history")
            await page.get_by_role("button", name="Portfolio").click()
            await page.get_by_text("Transaction history").click()

            self.logger.info("Exporting transactions")
            await page.get_by_label("exports").click()
            async with page.expect_download() as download_info:
                self.logger.info("Downloading CSV")
                await page.get_by_text("CSV").click()
            download = await download_info.value

            tmpfile = tempfile.NamedTemporaryFile(
                prefix=account_name.replace(":", "_") + "_", suffix=".csv", delete=False
            )
            dest = Path(tmpfile.name)
            await download.save_as(dest)
            self.logger.info(f"Download successful {dest}")

            # Back to accounts
            await page.get_by_role("button", name="Portfolio").click()
            await page.get_by_role("link", name="Portfolio overview").click()

            stats += self._process(tx, dest, account_name)
            dest.unlink()

        return stats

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
    Date,Settlement Date,Symbol,Sedol,Quantity,Price,Description,Reference,Debit,Credit,Running Balance
    02/01/2025,06/01/2025,IGL5,BMWGBG2,100,£5.00,100 ISHS IIIETF  Del    5.00 S Date 06/01/25,00000AA000A,"£500.00",n/a,£1.00
    01/01/2025,01/01/2025,n/a,n/a,n/a,n/a,Debit card payment,n/a,n/a,"£400.00","£501.00"
    01/01/2025,01/01/2025,n/a,n/a,n/a,n/a,Gross interest to 24/12/24,n/a,n/a,£1.00,"£101.00"
    01/01/2025,01/01/2025,n/a,n/a,n/a,n/a,Basic rate tax relief 06/11/24-05/12/24,n/a,n/a,"£25.00","£100.00"
    """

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
    ):
        if "Settlement Date" in header.columns:
            return super()._dispatch(tx, path, header, reader)
        elif "Price" in header.columns:
            stats = self._process_balance(tx, path, header, reader)
            timestamp = datetime.fromtimestamp(path.stat().st_ctime, UTC)
            archive_name = f"balances-{timestamp:%Y-%m-%d}.csv"
            self._archive(path, archive_name)
            return stats
        else:
            raise csv.InvalidFormat(f"Not valid ii csv import (columns: {header.columns})")

    def _process_balance(
        self,
        tx: db.Transaction,
        path: Path,
        header: csv.Header,
        reader: Iterator,
    ):
        journal = data.Journal.open(self.cfg)
        symbol_col = header.required("Symbol")
        qty_col = header.required("Qty")

        entries = []
        timestamp = datetime.fromtimestamp(path.stat().st_ctime, UTC).replace(microsecond=0)
        assert self.icfg.account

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
            entry = data.AddAssertionEntry(assertion, self.icfg.account)
            entries.append(entry)

        self.logger.info("%d balance assertions", len(entries))
        journal.log(
            tx,
            entries,
            description=f"Import of balances {path}",
            source={"csv": str(path)},
        )
        return utils.ImportStats()

    def _expand_posting(
        self,
        header,
        row,
        posting,
    ):
        symbol_col = header.required("Symbol")
        sedol_col = header.required("Sedol")

        symbol = row[symbol_col] if row[symbol_col] != "n/a" else row[sedol_col] if row[sedol_col] != "n/a" else None
        if "S Date " not in posting.description or not symbol:
            # process as default
            if symbol:
                posting = posting._replace(payee=symbol)
            return [posting]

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
        return postings
