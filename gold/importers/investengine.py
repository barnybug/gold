import asyncio
import codecs
import re
from collections.abc import Iterator
from dataclasses import astuple, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from playwright.async_api import Playwright, TimeoutError

from .. import config, data, db, models, rules, utils
from . import bitwarden, csv
from .browser import BrowserImporter

# 2025-02-10T17:36,SIPP top up,Done,10000,Payment Received,Cash Personal Pension
# 2025-02-10T17:51,SIPP rebate,Processing,2500,SIPP rebate,Cash Personal Pension
# 2025-02-14T06:11,Portfolio transfer out,Done,-10000,Transfer out to portfolio IP01925827,Cash Personal Pension
# 2025-02-14T06:11,Portfolio transfer in,Done,10000,Transfer in from portfolio IP01912775,iShares UK Gilts 0-5yr
# 2025-02-14T14:57,Purchase,Awaiting settlement,-10000,Purchase of 1861.157640 iShares UK Gilts 0-5yr @ £5.37.
# External Ref = IO01603235,iShares UK Gilts 0-5yr


@dataclass
class Row:
    date: datetime
    type_: str
    status: str
    total: Decimal
    description: str
    portfolio_name: str


class Importer(BrowserImporter):
    async def _run(self, playwright: Playwright, page, tx: db.Transaction):
        assert self.icfg.account
        playwright.selectors.set_test_id_attribute("data-test-id")

        self.logger.debug("Opening https://investengine.com/login/")
        await page.goto("https://investengine.com/login/")

        try:
            # Accept cookies
            await page.get_by_role("button", name="Accept all").click(timeout=500)
        except TimeoutError:
            pass

        self.logger.debug("Logging in")
        email, password = await self.get_credentials()
        await page.get_by_test_id("loginIdentifierField").fill(email)
        await page.get_by_test_id("loginPasswordField").fill(password)
        await page.get_by_test_id("loginSubmitButton").click()
        # TODO: 2FA
        await page.wait_for_url("https://investengine.com/dashboard/", timeout=120_000)
        await asyncio.sleep(1.0)  # wait for dynamic content to load

        portfolios = {}
        # Fetch all portfolio ids whilst on this page
        for account in ("GIA", "SIPP"):
            # Get list of portfolios for this account
            test_id = account.lower() + "Portfolios"
            portfolio_buttons = await page.get_by_test_id(test_id).get_by_role("button").all()
            while True:
                portfolio_ids = [await a.get_attribute("data-portfolio-id") for a in portfolio_buttons]
                if all(id is not None for id in portfolio_ids):
                    break
                await asyncio.sleep(1.0)

            self.logger.debug(f"Account {account} Portfolio ids: {portfolio_ids}")
            portfolios[account] = portfolio_ids

        entries = []
        for account in ["GIA", "SIPP"]:
            rows = []
            # Get transactions for each portfolio
            for portfolio_id in portfolios[account]:
                url = f"https://investengine.com/dashboard/transactions/?portfolio_id={portfolio_id}"
                self.logger.debug(f"Opening {url}")
                await page.goto(url)
                for i, row in enumerate(await page.get_by_test_id("transaction").all()):
                    await row.click()  # expand

                    type_ = await row.get_by_test_id(f"transaction{i}transactionType").text_content()
                    date = await row.get_by_test_id("transactionDate").text_content()
                    date = datetime.strptime(date, "%d %b %Y %H:%M")  # 11 Feb 2025 14:13
                    status = await row.get_by_test_id(f"transaction{i}transactionStatus").text_content()
                    total = await row.get_by_test_id(f"transaction{i}transactionSum").text_content()
                    total = re.sub(r"[^-.0-9]", "", total)
                    total = Decimal(total)
                    description = await row.get_by_test_id("transactionDescription").inner_text()
                    parts = description.split("\n")
                    # Referral Bonus\nCash General
                    entry = Row(date, type_, status, total, parts[0], parts[1])
                    self.logger.debug("Entry: %s", entry)
                    rows.append(entry)

                    await row.click()  # collapse

            if not rows:
                self.logger.warning("No rows, skipping")
                continue

            rows.sort(key=lambda entry: entry.date)

            for row in rows:
                if row.type_ in ("Portfolio transfer out", "Portfolio transfer in"):
                    continue  # Ignore transfers between portfolios

                if row.status == "Processing":
                    continue  # Ignore SIPP rebates until they're done

                posting = models.simple_posting(
                    timestamp=row.date,
                    description=row.description,
                    amount=row.total,
                    currency="GBP",
                )
                account_name = f"{self.icfg.account}:{account}"
                posting = rules.apply(self.cfg.rules, posting, account_name)

                if row.type_ in ("SIPP top up", "SIPP rebate", "Top up", "Dividend"):
                    entries.append(data.AddPostingEntry(posting, account_name, None))
                elif row.type_ in ("Purchase", "Sale"):
                    entries.extend(self._units_entries(row, posting, account_name))
                else:
                    raise csv.InvalidFormat(f"Unhandled transaction {row.type_!r} investengine import")

        postings = [e.posting for e in entries if isinstance(e, data.AddPostingEntry)]
        total = len(entries)
        entries = data.dedup_entries(tx, entries)
        self.logger.info("%d new/%d entries", len(entries), total)
        if not entries:
            return None

        journal = data.Journal.open(self.cfg)
        created = journal.log(
            tx,
            entries,
            description=f"Import of {self.icfg.module} {self.account}",
            source={self.icfg.module: self.icfg.source},
        )
        return utils.ImportStats.postings(postings, created)

    def _units_entries(self, row, posting, account_name):
        # parse full description for units, price, and symbol
        # Purchase of 1861.157640 iShares UK Gilts 0-5yr @ £5.37. External Ref = IO01603235
        m = re.search(r"(Purchase|Sale) of ([0-9.]+) ([^@]+) @ £([0-9.]+)\. External Ref = ([\w]+)", row.description)
        if not m:
            raise csv.InvalidFormat(f"Failed to parse {row.description} investengine transaction line")

        _, units, investment_name, price, external_ref = m.groups()
        symbol = utils.NAME_TO_SYMBOL[investment_name]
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
            cost_amount=-posting.amount,  # amount is negative, so cost should be positive
            cost_currency=posting.currency,
        )
        postings = [
            posting._replace(payee=symbol),
            asset,
        ]
        return [data.AddPostingEntry(posting, account_name, external_ref) for posting in postings]
