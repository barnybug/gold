import asyncio

import pytest
from textual.app import App

from gold import config
from gold import db
from gold.ui.balance import BalanceScreen, TransactionScreen
from gold.ui.postings import BalancingTable

from helpers import sample_accounts, sample_postings


def press(screen: TransactionScreen, postings, *keys: str):
    """Show postings on screen, press keys, and return the resulting postings."""

    async def run():
        app = App()
        async with app.run_test() as pilot:
            screen.postings = postings
            await app.push_screen(screen)
            await pilot.press(*keys)
            await pilot.pause()
            assert app.screen is screen
            return screen.query_one(BalancingTable).postings

    return asyncio.run(run())


@pytest.mark.parametrize("key", ["b", "shift+enter", "d"])
def test_keys_without_postings(tmp_db: db.Connection, tmp_cfg: config.Config, key: str):
    assert press(TransactionScreen(tmp_cfg, tmp_db), [], key) == []


def test_balance_single_posting(tmp_db: db.Connection, tmp_cfg: config.Config):
    """With nothing to balance against, the amount is left alone"""
    (account,) = sample_accounts(1, tmp_db)
    postings = list(sample_postings(1, tmp_db, account_id=account.id))
    assert press(TransactionScreen(tmp_cfg, tmp_db), postings, "b") == postings


def test_balance_selected_posting(tmp_db: db.Connection, tmp_cfg: config.Config):
    (account,) = sample_accounts(1, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=account.id)
    result = press(TransactionScreen(tmp_cfg, tmp_db), [p1, p2], "b")
    assert result == [p1._replace(amount=-p2.amount, cost_amount=-p2.amount), p2]


class BalanceApp(App):
    BINDINGS = [("b", "app.push_screen('balance')", "Balance")]

    def __init__(self, cfg: config.Config, conn: db.Connection):
        super().__init__()
        self.balance = BalanceScreen(cfg, conn, [])

    def on_mount(self):
        self.install_screen(self.balance, "balance")

    @property
    def reviewing(self):
        """Ids of the postings shown on the balance screen, or None if it is closed"""
        if self.screen is not self.balance:
            return None
        return [p.id for p in self.balance.query_one(BalancingTable).postings]


def test_open_with_nothing_pending(tmp_db: db.Connection, tmp_cfg: config.Config):
    async def run():
        app = BalanceApp(tmp_cfg, tmp_db)
        async with app.run_test() as pilot:
            for _ in range(3):
                await pilot.press("b")
                await pilot.pause()
                assert app.reviewing is None

    asyncio.run(run())


def test_reopen_shows_new_postings(tmp_db: db.Connection, tmp_cfg: config.Config):
    (account,) = sample_accounts(1, tmp_db)

    async def run():
        app = BalanceApp(tmp_cfg, tmp_db)
        async with app.run_test() as pilot:
            await pilot.press("b")
            await pilot.pause()
            assert app.reviewing is None

            (p1,) = sample_postings(1, tmp_db, account_id=account.id)
            await pilot.press("b")
            await pilot.pause()
            assert app.reviewing == [p1.id]

    asyncio.run(run())


def test_reopen_keeps_place(tmp_db: db.Connection, tmp_cfg: config.Config):
    (account,) = sample_accounts(1, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=account.id)

    async def run():
        app = BalanceApp(tmp_cfg, tmp_db)
        async with app.run_test() as pilot:
            seen = []
            # closing part way through resumes there; skipping them all starts again
            for keys in (["b"], ["s"], ["escape"], ["b"], ["s"], ["b"]):
                await pilot.press(*keys)
                await pilot.pause()
                seen.append(app.reviewing)
            assert seen == [[p1.id], [p2.id], None, [p2.id], None, [p1.id]]

    asyncio.run(run())
