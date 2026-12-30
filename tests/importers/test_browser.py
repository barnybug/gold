import asyncio
import pickle
from unittest.mock import AsyncMock, MagicMock

import pytest

from gold import config
from gold.importers import browser

PREVIOUS = {"balances": {"Assets:ISA": "1.00"}, "last_refresh": "earlier"}


class Importer(browser.BrowserImporter):
    async def _run(self, playwright, page, tx, force):
        self.state["balances"] = {"Assets:ISA": "2.00"}
        if self.error:
            raise self.error


@pytest.fixture
def state_path(tmp_cfg):
    return tmp_cfg.data / "test.broker.state"


@pytest.fixture
def chromium():
    page = AsyncMock()
    page.on = page.get_by_role = MagicMock()
    page.content.return_value = ""
    chromium = AsyncMock()
    chromium.launch_persistent_context.return_value.pages = [page]
    return chromium


@pytest.fixture
def run(tmp_cfg, tmp_path, state_path, chromium, monkeypatch):
    monkeypatch.chdir(tmp_path)  # failures save a screenshot
    monkeypatch.setattr(browser, "PROFILES", tmp_path / "profiles")
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=MagicMock(chromium=chromium))
    manager.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(browser, "async_playwright", lambda: manager)

    def run(error=None):
        """Import with a new importer, as each `gold import` does, and return the saved state."""
        importer = Importer(tmp_cfg, config.Importer(module="test", source="broker"))
        importer.error = error
        asyncio.run(importer.run(MagicMock(), force=False))
        return pickle.loads(state_path.read_bytes())

    return run


def test_profile_is_private(run, chromium, tmp_path):
    run()
    profile = chromium.launch_persistent_context.call_args.args[0]
    assert profile == tmp_path / "profiles" / "test.broker"
    assert profile.stat().st_mode & 0o777 == 0o700


def test_success_saves_state(run):
    state = run()
    assert state["balances"] == {"Assets:ISA": "2.00"}
    assert state["last_refresh"]


@pytest.mark.parametrize("previous", [None, PREVIOUS])
def test_failure_forgets_balances(run, state_path, previous):
    if previous:
        state_path.write_bytes(pickle.dumps(previous))
    assert run(error=ValueError("download failed")) == (previous or {})


@pytest.mark.parametrize("error", [None, ValueError("download failed")])
def test_old_cookies_removed(run, state_path, error):
    state_path.write_bytes(pickle.dumps({**PREVIOUS, "cookies": [{"name": "session"}]}))
    assert "cookies" not in run(error=error)
