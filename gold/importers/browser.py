import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, Locator, Page, Playwright, Response, TimeoutError, async_playwright

from .. import config, credentials, data, db, models, rules, utils
from . import Importer as BaseImporter
from . import csv


# Each importer keeps a browser profile here between runs, so that sites see the same browser each time.
# Kept out of cfg.data, which may be synced: a profile holds live sessions and belongs to one machine.
PROFILES = Path("~/.local/share/gold/browser").expanduser()


class BrowserImporter(BaseImporter):
    async def run(self, conn: db.Connection, force: bool, debug: bool = False):
        with conn.begin() as tx:
            async with async_playwright() as playwright:
                # Setup
                context, page = await self._launch(playwright)
                # Cookie dialogs can turn up seconds after the page, so accept them whenever they get in the way
                accept_all = page.get_by_role("button", name="Accept all")
                await page.add_locator_handler(accept_all, self._accept_cookies)
                # Run
                success = False
                try:
                    result = await self._run(playwright, page, tx, force)
                    success = True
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
                    if not success:
                        # Forget balances noted by this run, or the next would skip accounts that weren't imported
                        self._load_state()
                    self.state.pop("cookies", None)  # kept here before there were profiles
                    self._save_state(refreshed=success)
                    await context.close()
                return None

    async def _launch(self, playwright: Playwright) -> tuple[BrowserContext, Page]:
        profile = PROFILES / self.id
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        context = await playwright.chromium.launch_persistent_context(
            profile,
            headless=False,
            no_viewport=True,
            # Otherwise navigator.webdriver is set, which bot checks look for
            args=["--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )
        page = context.pages[0] if context.pages else await context.new_page()
        page.on("response", self._log_refused)
        return context, page

    async def _accept_cookies(self, button: Locator):
        await button.click()
        self.logger.info("Accepted Cookies")

    def _log_refused(self, response: Response):
        if response.status in (403, 405, 429):
            # Leave out the query string, as login URLs carry tokens in it
            url = urlsplit(response.url)
            self.logger.warning("Refused: %d %s %s%s", response.status, response.request.method, url.netloc, url.path)

    async def _run(self, playwright: Playwright, page: Page, tx: db.Transaction, force: bool):
        raise NotImplementedError

    async def get_credentials(self, mfa=False):
        plugin = credentials.load_plugin(self.cfg)
        login = await plugin.get(f"{self.icfg.module} {self.icfg.source}", mfa=mfa)
        if mfa:
            return login.username, login.password, login.totp
        return login.username, login.password
