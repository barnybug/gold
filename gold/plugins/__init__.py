import abc
from collections.abc import Generator
from typing import Any

from .. import config, db, models


class BasePlugin(abc.ABC):
    @abc.abstractmethod
    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
        imported_account_ids: list[int],
    ) -> Generator[list[models.Posting], Any]: ...


def load_plugin(name: str, cfg: config.Config, imported_account_ids: list[int]) -> BasePlugin:
    mod = __import__(f"gold.plugins.{name}", fromlist=["gold.plugins"])
    instance = mod.create(cfg)
    instance.imported_account_ids = imported_account_ids
    return instance


def load_plugins(cfg: config.Config, plugins: list[str], imported_account_ids: list[int]):
    return [load_plugin(name, cfg, imported_account_ids) for name in plugins]
