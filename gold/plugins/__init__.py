import abc
from collections.abc import Iterable, Iterator

from .. import config, db, models


class BasePlugin(abc.ABC):
    def __init__(self, cfg: config.Config, imported_account_ids: Iterable[int] = ()):
        self.cfg = cfg
        # Accounts populated by importers: a posting predicted on one is pending until imported
        self.imported_account_ids = frozenset(imported_account_ids)

    @property
    def name(self) -> str:
        return self.__module__.rsplit(".", 1)[-1]

    def warm_up(self):  # noqa: B027
        """Do any slow imports ahead of the first prediction. Called from a background thread."""

    @abc.abstractmethod
    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
    ) -> Iterator[list[models.Posting]]:
        """Suggest postings that would balance `postings`, best first."""

    def auto(self, tx: db.Transaction, postings: list[models.Posting]) -> list[models.Posting] | None:
        """Postings that certainly balance `postings`, to apply without review; None if not certain."""
        return None


def load_plugin(name: str, cfg: config.Config, imported_account_ids: list[int]) -> BasePlugin:
    mod = __import__(f"gold.plugins.{name}", fromlist=["gold.plugins"])
    return mod.create(cfg, imported_account_ids)


def load_plugins(cfg: config.Config, plugins: list[str], imported_account_ids: list[int]):
    return [load_plugin(name, cfg, imported_account_ids) for name in plugins]
