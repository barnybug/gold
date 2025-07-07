import asyncio
import datetime
import inspect
import logging
import pickle
from pathlib import Path

from textual.reactive import reactive

from .. import config, db, utils


class Manager:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.importers = []

    def create(self):
        for icfg in self.cfg.importers:
            try:
                mod = __import__(f"gold.importers.{icfg.module}", fromlist=["gold.importers"])
                importer = mod.Importer(self.cfg, icfg)
                self.importers.append(importer)
            except Exception:
                logging.exception("Failed to create importer %s (%s)", icfg.module, icfg.source)
                continue

    async def check_all(self, conn: db.Connection, force: bool):
        awaitables = []

        async def call_importer(importer: Importer):
            try:
                result = importer.run(conn, force=force)
                if inspect.isawaitable(result):
                    return await result
                return result
            except Exception as ex:
                importer.logger.exception("Importer failed: %s", ex)
            return None

        awaitables = [call_importer(importer) for importer in self.importers if not importer.icfg.manual]
        return awaitables


class Importer:
    last_status = reactive(str)

    def __init__(self, cfg: config.Config, icfg: config.Importer):
        super().__init__()
        self.cfg = cfg
        self.icfg = icfg

        self.logger = logging.getLogger(self.id)
        self.state_path = cfg.data / f"{self.id}.state"
        if self.state_path.exists():
            self._load_state()
        else:
            self.state = {}

    @property
    def id(self):
        if "/" in self.icfg.source:
            path = Path(self.icfg.source)
            name = path.parent.name.lower()
            return f"{self.icfg.module}.{name}"
        return f"{self.icfg.module}.{self.icfg.source}"

    @property
    def account(self):
        if self.icfg.account:
            return self.icfg.account
        if self.icfg.accounts:
            return ", ".join(self.icfg.accounts.values())
        return "unknown"

    def _load_state(self):
        with self.state_path.open("rb") as f:
            self.state = pickle.load(f)  # noqa

    def _save_state(self, refreshed=False):
        if refreshed:
            self.state["last_refresh"] = datetime.datetime.utcnow()
        with self.state_path.open("wb") as f:
            pickle.dump(self.state, f)

    def refresh_due(self):
        if last_refresh := self.state.get("last_refresh"):
            age = datetime.datetime.now() - last_refresh
            if age < datetime.timedelta(hours=8):
                self.logger.info("Skipped: last refresh %s", last_refresh)
                return False
        return True

    @property
    def last_refresh(self):
        return self.state.get("last_refresh")

    def status(self, message: str):
        self.logger.info(message)
        # self.last_status = message

    async def run(self, conn: db.Connection, force: bool, debug: bool = False):
        raise NotImplementedError()
