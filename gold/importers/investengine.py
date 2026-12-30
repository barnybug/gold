import asyncio
import codecs
import re
from collections.abc import Iterator
from dataclasses import astuple, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from playwright.async_api import Page, Playwright, expect

from .. import config, data, db, models, rules, utils
from . import csv
from .browser import BrowserImporter

# 2025-01-01T10:00,SIPP top up,Done,100,Payment Received,Cash Personal Pension
# 2025-01-01T10:01,SIPP rebate,Processing,25,SIPP rebate,Cash Personal Pension
# 2025-01-02T10:00,Portfolio transfer out,Done,-100,Transfer out to portfolio IP00000001,Cash Personal Pension
# 2025-01-02T10:00,Portfolio transfer in,Done,100,Transfer in from portfolio IP00000002,iShares UK Gilts 0-5yr
# 2025-01-02T11:00,Purchase,Awaiting settlement,-100,Purchase of 20.000000 iShares UK Gilts 0-5yr @ £5.00.
# External Ref = IO00000001,iShares UK Gilts 0-5yr


@dataclass
class Row:
    date: datetime
    type_: str
    status: str
    total: Decimal
    description: str
    portfolio_name: str


class Importer(BrowserImporter):
    async def _run(self, playwright: Playwright, page: Page, tx: db.Transaction, force: bool):
        assert self.icfg.accounts
        playwright.selectors.set_test_id_attribute("data-test-id")

        self.logger.info("Opening https://investengine.com/login/")
        await page.goto("https://investengine.com/login/")

        # The browser profile may mean we're already logged in
        login_field = page.get_by_test_id("loginIdentifierField")
        await expect(login_field.or_(page.locator("[data-portfolio-id]")).first).to_be_visible(timeout=30_000)
        if await login_field.is_visible():
            email, password = await self.get_credentials()
            self.logger.info("Logging in")
            await login_field.fill(email)
            await page.get_by_test_id("loginPasswordField").fill(password)
            await page.get_by_role("button", name="Log in", exact=True).click()
            # TODO: 2FA
            self.logger.info("Opening dashboard")
            await page.wait_for_url("https://investengine.com/dashboard/", timeout=120_000)
        else:
            self.logger.info("Already logged in")
        await asyncio.sleep(3.0)  # wait for dynamic content to load

        # Fetch all portfolio ids
        self.logger.info("Getting portfolio ids")
        await page.locator("[data-portfolio-id]").first.wait_for()
        portfolio_ids = [
            await portfolio.get_attribute("data-portfolio-id")
            for portfolio in await page.locator("[data-portfolio-id]").all()
        ]
        self.logger.debug("%d portfolios", len(portfolio_ids))

        entries = []
        postings = []
        for portfolio_id in portfolio_ids:
            # Get portfolio name
            url = f"https://investengine.com/dashboard/portfolio/{portfolio_id}/"
            self.logger.info(f"Opening {url}")
            await page.goto(url)
            title = await page.get_by_test_id("goalSubtitle").text_content() or ""
            if title not in self.icfg.accounts:
                self.logger.warning("Account %r not configured", title)
                continue
            account_name = self.icfg.accounts[title]
            # if "General" in title:
            #     account = "GIA"
            # elif "Pension" in title:
            #     account = "SIPP"
            # elif "ISA" in title:
            #     account = "ISA"
            # else:
            #     raise ValueError(f"Unknown account type: {title}")
            self.logger.debug(f"Portfolio title: {title} -> {account_name}")
            # Get transactions for each portfolio
            url = f"https://investengine.com/dashboard/transactions/?portfolio_id={portfolio_id}"
            self.logger.info(f"Opening {url}")
            await page.goto(url)

            rows = []

            txs = page.get_by_test_id("transaction")
            no_txs = page.get_by_test_id("dashboardTransactionsNoTransactions")
            await expect(txs.or_(no_txs).first).to_be_visible()

            for row in await page.get_by_test_id("transaction").all():
                await row.click()  # expand

                type_ = await row.locator(".Transaction-Type").text_content()
                type_ = type_.replace("\xa0", " ")
                date = await row.get_by_test_id("transactionDate").text_content()
                # date = await row.locator(".Transaction-State-Wrapper span.Text_muted").text_content()
                date = datetime.strptime(date, "%d %b %Y %H:%M")  # 01 Jan 2025 10:00
                status = await row.get_by_test_id(re.compile("transactionStatus")).text_content()
                total = await row.get_by_test_id(re.compile("transactionSum")).text_content()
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

            keys = set()
            tx_lookup = {}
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
                posting = rules.apply(self.cfg.rules, posting, account_name)

                if row.type_ in ("SIPP top up", "SIPP rebate", "Top up", "Dividend"):
                    row_postings = [posting]
                    external_ref = None
                elif row.type_ in ("Purchase", "Sale"):
                    row_postings, external_ref = self._units_postings(row, posting, account_name)
                else:
                    raise csv.InvalidFormat(f"Unhandled transaction {row.type_!r} investengine import")

                for i, p in enumerate(row_postings):
                    if p.key is None:
                        row_postings[i] = p._replace(key=data.keygen(p, account_name, keys))
                        if external_ref:
                            tx_lookup[p.key] = external_ref

                postings.extend(row_postings)

            account_entries = self._create_entries(tx, account_name, [], postings, tx_lookup)
            entries.extend(account_entries)

        total = len(entries)
        self.logger.info("%d new/%d entries", len(entries), total)
        if not entries:
            return utils.ImportStats()

        journal = data.Journal.open(self.cfg)
        created = journal.log(
            tx,
            entries,
            description=f"Import of {self.icfg.module}",
            source={self.icfg.module: self.icfg.source},
        )
        return utils.ImportStats.postings(postings, created)

    def _units_postings(self, row, posting, account_name):
        # parse full description for units, price, and symbol
        # Purchase of 20.000000 iShares UK Gilts 0-5yr @ £5.00. External Ref = IO00000001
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
        return postings, external_ref
