import asyncio
from pathlib import Path

from playwright.async_api import Page, Playwright, TimeoutError, async_playwright

from .. import config, credentials, data, db, models, rules, utils
from . import Importer as BaseImporter
from . import csv


class BrowserImporter(BaseImporter):
    async def run(self, conn: db.Connection, force: bool, debug: bool = False):
        with conn.begin() as tx:
            async with async_playwright() as playwright:
                # Setup
                browser = await playwright.chromium.launch(headless=False)
                context = await browser.new_context(no_viewport=True)
                page = await context.new_page()
                await self.load_cookies(context)
                # Run
                try:
                    result = await self._run(playwright, page, tx, force)
                    self._save_state(refreshed=True)
                    self.logger.info("Success: %s", result)
                    return result
                except Exception as ex:
                    self.logger.exception("Failure running: %s", ex)
                    if debug:
                        # wait with browser open for debugging
                        await asyncio.sleep(60_000)
                    else:
                        # grab screenshot
                        await page.screenshot(path="screenshot.png", full_page=True)
                        self.logger.info("Screenshot saved to screenshot.png")
                        html = await page.content()
                        Path("page.html").write_text(html)
                        self.logger.info("Page html saved to page.html")
                finally:
                    await self.save_cookies(context)
                    await browser.close()
                return None

    async def _run(self, playwright: Playwright, page: Page, tx: db.Transaction, force: bool):
        raise NotImplementedError

    async def get_credentials(self, mfa=False):
        plugin = credentials.load_plugin(self.cfg)
        login = await plugin.get(f"{self.icfg.module} {self.icfg.source}", mfa=mfa)
        if mfa:
            return login.username, login.password, login.totp
        return login.username, login.password

    async def load_cookies(self, context):
        if cookies := self.state.get("cookies"):
            self.logger.debug("Loaded %d cookies", len(cookies))
            await context.add_cookies(cookies)

    async def save_cookies(self, context):
        self.state["cookies"] = cookies = await context.cookies()
        self.logger.debug("Saved %d cookies", len(cookies))
