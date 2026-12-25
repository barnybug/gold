import asyncio
import json
import signal
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest
from textual.app import App
from textual.widgets import Input

from gold import config, credentials
from gold.credentials import bitwarden, bramble
from gold.ui.app import GoldApp
from gold.ui.dialog import PasswordDialog

BITWARDEN = """#!/bin/sh
case "$*" in
  "status") [ "$BW_SESSION" = "session" ] && echo '{"status": "unlocked"}' || echo '{"status": "locked"}'; exit ;;
  "unlock --raw --passwordenv GOLD_BW_PASSWORD")
    [ "$GOLD_BW_PASSWORD" = "right" ] || { echo "decryption failed" >&2; exit 1; }
    echo session; exit ;;
esac
[ "$BW_SESSION" = "session" ] || { echo "Vault is locked." >&2; exit 1; }
case "$*" in
  "list items --search ii alice") echo '[
    {"id": "0", "name": "ii alice", "login": null},
    {"id": "1", "name": "II Alice", "login": {"username": "alice", "password": "pw"}},
    {"id": "2", "name": "ii alice old", "login": {"username": "old", "password": "old"}}]' ;;
  "list items --search "*) echo '[]' ;;
  "get totp 1") echo 123456 ;;
  *) echo "unexpected $*" >&2; exit 1 ;;
esac
"""

BRAMBLE = """#!/bin/sh
case "$*" in
  "status --json") echo '{"success": true, "selected": {"id": "v", "name": "V"}, "unlocked": {"id": "v"}}' ;;
  "search ii alice --type login --json") echo '{"success": true, "entries": [
    {"id": "1", "name": "II Alice"}, {"id": "2", "name": "ii alice old"}]}' ;;
  "search "*) echo '{"success": true, "entries": []}' ;;
  "get 1 --json")
    echo '{"success": true, "entry": {"fields": {"username": "alice", "password": "pw"}}}' ;;
  "totp 1 --json") echo '{"success": true, "code": "123456"}' ;;
  *) echo '{"success": false, "error": "unexpected"}'; exit 1 ;;
esac
"""


@pytest.fixture
def install(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("BW_SESSION", "session")
    monkeypatch.setattr(credentials, "unlocker", credentials.Unlocker())
    monkeypatch.setattr(bitwarden.Plugin, "session", None)
    monkeypatch.setattr(bramble, "on_exit", lambda fn: None)
    monkeypatch.setattr(bramble.Plugin, "lock_on_exit", False)
    for module in (bitwarden, bramble):
        monkeypatch.setattr(module, "unlocker", credentials.unlocker)

    def install(command: str, script: str):
        path = tmp_path / command
        path.write_text(script)
        path.chmod(0o755)

    return install


def get(plugin: str, name: str, mfa: bool = False):
    cfg = config.Config(importers=[], credentials=config.Credentials(plugin=plugin))
    return asyncio.run(credentials.load_plugin(cfg).get(name, mfa=mfa))


@pytest.mark.parametrize("plugin,command,script", [("bitwarden", "bw", BITWARDEN), ("bramble", "bramble", BRAMBLE)])
def test_get(install, plugin, command, script):
    with pytest.raises(credentials.CredentialsError, match="not installed"):
        get(plugin, "ii alice")
    install(command, script)
    # The exact name wins over other search results
    assert get(plugin, "ii alice") == credentials.Credentials("alice", "pw")
    assert get(plugin, "ii alice", mfa=True) == credentials.Credentials("alice", "pw", "123456")
    with pytest.raises(credentials.CredentialsError, match="found 0"):
        get(plugin, "ii bob")


def test_bitwarden_logged_out(install):
    install("bw", """#!/bin/sh\necho '{"status": "unauthenticated"}'\n""")
    with pytest.raises(credentials.CredentialsError, match="bw login"):
        get("bitwarden", "ii alice")


def test_bramble_error(install):
    error = json.dumps({"success": False, "error": "locked"})
    install("bramble", f"#!/bin/sh\necho '{error}'\nexit 1\n")
    with pytest.raises(credentials.CredentialsError, match="locked"):
        get("bramble", "ii alice")


def test_select():
    entries = [{"name": "ii alice (isa)"}, {"name": "ii alice (sipp)"}]
    assert credentials.select(entries[:1], "ii alice") == entries[0]
    with pytest.raises(credentials.CredentialsError, match="found 2"):
        credentials.select(entries, "ii alice")


def test_repr_hides_secrets():
    assert "pw" not in repr(credentials.Credentials("alice", "pw", "123456"))
    assert "123456" not in repr(credentials.Credentials("alice", "pw", "123456"))


LOCKABLE = """#!/bin/sh
state="${0%/*}/unlocked"
case "$*" in
  "status --json")
    [ -e "$state" ] && unlocked='{"id": "v"}' || unlocked=null
    echo '{"success": true, "selected": {"id": "v", "name": "V"}, "unlocked": '"$unlocked"'}'; exit ;;
  "unlock v --master-password-stdin --json")
    read -r password
    if [ "$password" = "right" ]; then : > "$state"; echo '{"success": true}'
    else echo '{"success": false, "error": "Incorrect master password"}'; exit 1; fi; exit ;;
  "lock") /bin/rm "$state"; echo locked >> "${0%/*}/log"; exit ;;
esac
[ -e "$state" ] || { echo '{"success": false, "error": "locked"}'; exit 1; }
""" + BRAMBLE.removeprefix("#!/bin/sh\n")


class ImportApp(App):
    """Looks up credentials from a worker, as the importers do"""

    CSS_PATH = Path(credentials.__file__).parents[1] / "ui" / "gold.css"
    ask_password = GoldApp.ask_password
    results = ()

    def __init__(self, plugin: str):
        super().__init__()
        self.plugin = plugin

    def on_mount(self):
        credentials.unlocker.ask = self.ask_password
        self.run_worker(self.lookup())

    async def lookup(self):
        cfg = config.Config(importers=[], credentials=config.Credentials(plugin=self.plugin))
        # Each importer loads its own
        gets = [credentials.load_plugin(cfg).get("ii alice") for _ in range(3)]
        self.results = await asyncio.gather(*gets, return_exceptions=True)
        self.results += await asyncio.gather(credentials.load_plugin(cfg).get("ii alice"), return_exceptions=True)


def unlock_with_dialog(plugin: str, *passwords: str | None):
    """Answer each dialog in turn (None cancels), and return the lookups' results"""

    def asking(app, previous):
        return isinstance(app.screen, PasswordDialog) and app.screen is not previous

    async def until(pilot, condition):
        for _ in range(200):
            if condition():
                return
            await pilot.pause(0.02)
        raise AssertionError("timed out")

    async def run():
        app = ImportApp(plugin)
        async with app.run_test() as pilot:
            previous = None
            for password in passwords:
                await until(pilot, partial(asking, app, previous))
                previous = app.screen
                assert (previous.error is not None) == (password != passwords[0])
                assert previous.query_one(Input).password
                await pilot.press(*([*password, "enter"] if password else ["escape"]))
            await until(pilot, lambda: app.results)
            assert not isinstance(app.screen, PasswordDialog)
        return app.results

    return asyncio.run(run())


@pytest.fixture(params=["bitwarden", "bramble"])
def locked(request, install, monkeypatch):
    """A plugin with a locked vault"""
    if request.param == "bitwarden":
        install("bw", BITWARDEN)
        monkeypatch.setenv("BW_SESSION", "expired")
    else:
        install("bramble", LOCKABLE)
    return request.param


def test_unlock_dialog_shared_and_retried(locked):
    assert unlock_with_dialog(locked, "wrong", "right") == [credentials.Credentials("alice", "pw")] * 4


def test_unlock_dialog_cancelled(locked):
    """Cancelling holds for the other importers, including later ones"""
    results = unlock_with_dialog(locked, None)
    assert [type(r) for r in results] == [credentials.CredentialsError] * 4


def test_locked_without_terminal(locked, monkeypatch):
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    with pytest.raises(credentials.CredentialsError, match="locked"):
        get(locked, "ii alice")


UNLOCK_AND_EXIT = """
import asyncio, signal, sys
from gold import config, credentials

async def ask(question, error):
    return "right"

credentials.unlocker.ask = ask
cfg = config.Config(importers=[], credentials=config.Credentials(plugin="bramble"))
asyncio.run(credentials.load_plugin(cfg).get("ii alice"))
if sys.argv[1] != "0":
    signal.raise_signal(int(sys.argv[1]))
"""


@pytest.mark.parametrize("signum", [0, signal.SIGHUP, signal.SIGTERM])
@pytest.mark.parametrize("already_unlocked", [False, True])
def test_bramble_relocked_on_exit(install, tmp_path, signum, already_unlocked):
    install("bramble", LOCKABLE)
    state = tmp_path / "unlocked"
    if already_unlocked:
        state.touch()
    proc = subprocess.run([sys.executable, "-c", UNLOCK_AND_EXIT, str(int(signum))], timeout=30)
    assert proc.returncode == -signum
    # Left alone if gold didn't unlock it
    assert state.exists() == already_unlocked
    assert (tmp_path / "log").exists() != already_unlocked
