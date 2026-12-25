import abc
import asyncio
import atexit
import getpass
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .. import config


class CredentialsError(Exception):
    pass


@dataclass
class Credentials:
    username: str
    password: str = field(repr=False)
    totp: str | None = field(default=None, repr=False)


async def ask_terminal(question: str, error: str | None) -> str | None:
    if not sys.stdin.isatty():
        return None
    if error:
        print(error, file=sys.stderr)
    # Blocks the event loop, as a thread waiting for input couldn't be interrupted
    return getpass.getpass(f"{question}: ") or None


class Unlocker:
    """Unlocks a vault with a password from the user, asking just once for all the running importers."""

    def __init__(self):
        # Asks a question, along with why the last answer failed. Returns None if cancelled. Replaced by the UI.
        self.ask: Callable[[str, str | None], Awaitable[str | None]] = ask_terminal
        self.declined = False
        self._task: asyncio.Task | None = None

    def reset(self):
        """Ask again, even if last cancelled. Called as the user starts importing."""
        self.declined = False

    async def once(self, ensure_unlocked: Callable[[], Awaitable[None]]):
        """Check the vault and unlock it if needed, joining any check that's already running."""
        if self._task is None:
            self._task = asyncio.create_task(ensure_unlocked())
            self._task.add_done_callback(self._done)
        # Shielded, as other importers may be waiting too
        await asyncio.shield(self._task)

    def _done(self, task: asyncio.Task):
        self._task = None

    async def prompt(self, question: str, unlock: Callable[[str], Awaitable[None]]):
        """Ask for a password until `unlock` accepts it, by not raising CredentialsError."""
        error = None
        while not self.declined:
            password = await self.ask(question, error)
            if password is None:
                self.declined = True
                break
            try:
                return await unlock(password)
            except CredentialsError as ex:
                error = str(ex)
        raise CredentialsError("The vault is locked, and no password was given")


unlocker = Unlocker()


class BasePlugin(abc.ABC):
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.logger = logging.getLogger(self.__module__)

    @abc.abstractmethod
    async def get(self, name: str, mfa: bool = False) -> Credentials:
        """Look up the login called `name`, with its current 2FA code if `mfa`."""


def load_plugin(cfg: config.Config) -> BasePlugin:
    mod = __import__(f"gold.credentials.{cfg.credentials.plugin}", fromlist=["gold.credentials"])
    return mod.Plugin(cfg)


def select(entries: list[dict], name: str) -> dict:
    """The entry called `name` (ignoring case), or else the only search result."""
    matches = [e for e in entries if e["name"].casefold() == name.casefold()] or entries
    if len(matches) != 1:
        raise CredentialsError(f"Expected one login matching {name!r}, found {len(matches)}")
    return matches[0]


def on_exit(fn: Callable[[], None]):
    """Call `fn` as gold exits, including when its terminal is closed."""
    atexit.register(fn)

    def handler(signum, frame):
        # Then exit as it would have without this handler
        try:
            fn()
        finally:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    for signum in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(signum) == signal.SIG_DFL:
            signal.signal(signum, handler)


async def run(*args: str, stdin: str = "", env: dict[str, str] | None = None) -> tuple[int, str, str]:
    """Run a password manager's CLI, with `env` added to the environment.

    Its stdin isn't a terminal, so that it fails instead of prompting.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **(env or {})},
        )
    except FileNotFoundError as ex:
        raise CredentialsError(f"{args[0]} is not installed") from ex
    stdout, stderr = await proc.communicate(stdin.encode())
    assert proc.returncode is not None
    return proc.returncode, stdout.decode(), stderr.decode().strip()
