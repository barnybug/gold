import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from helpers import sample_posting
from textual.app import App

from gold import config, data, db, ui
from gold.ui.app import MainScreen, build_account_tree
from gold.ui.postings import JournalTable


class StyledApp(App):
    CSS_PATH = Path(ui.__file__).parent / "gold.css"  # hides the filters until they are used


@pytest.fixture
def shares(tmp_db: db.Connection, tmp_journal: data.Journal):
    quantities = [Decimal("0.0042"), Decimal("0.00000001"), Decimal("12.5")]
    entries = [
        data.AddPostingEntry(sample_posting(i)._replace(amount=q, currency="ACME"), "Assets:Broker", None)
        for i, q in enumerate(quantities)
    ]
    with tmp_db.begin() as tx:
        tmp_journal.log(tx, entries, "Shares", {})


def test_account_tree_totals(tmp_db: db.Connection, shares):
    with tmp_db.begin() as tx:
        assert build_account_tree(tx, closed=False).descendant_total == {"ACME": Decimal("12.50420001")}


@pytest.mark.parametrize(
    ["text", "expected"],
    [
        ("0.0042", ["0.0042"]),
        ("12.5", ["12.50"]),
        # not amounts, but look like numbers
        ("123456789012", []),
        ("nan", []),
        ("inf", []),
    ],
)
def test_search_amount(tmp_db: db.Connection, tmp_cfg: config.Config, shares, text, expected):
    async def run():
        app = StyledApp()
        async with app.run_test() as pilot:
            await app.push_screen(MainScreen(tmp_cfg, tmp_db))
            await pilot.press("/", *text)
            await pilot.pause()
            return [str(p.amount) for p in app.screen.query_one(JournalTable).postings]

    assert asyncio.run(run()) == expected
