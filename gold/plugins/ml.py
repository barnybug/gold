import itertools
import logging
from datetime import datetime, timedelta
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import config, db, models
from . import BasePlugin

# joblib and sklearn take over a second to import, so are only imported when needed
if TYPE_CHECKING:
    from sklearn.pipeline import Pipeline

logger = logging.getLogger("plugins.ml")


def transaction(query):
    rows = query.order_by("transaction_id")
    for _, group in itertools.groupby(rows, lambda t: t.transaction_id):
        yield list(group)


class BaseModel:
    EXPIRY_DAYS = 30

    def __init__(self, model: "Pipeline"):
        self.model = model

    @classmethod
    @cache
    def load(cls, path: Path):
        import joblib

        model = joblib.load(path)
        return cls(model)

    @classmethod
    def load_or_train(cls, path: Path, tx):
        expiry = datetime.now() - timedelta(days=cls.EXPIRY_DAYS)
        if path.exists():
            if path.stat().st_ctime < expiry.timestamp():
                logger.info("Retraining model as over %d days old", cls.EXPIRY_DAYS)
            else:
                return cls.load(path)

        model = cls.create_model()
        ret = cls(model)
        if not ret.train(tx):
            return None
        ret.save_model(path)
        return ret

    @classmethod
    def create_model(cls):
        from sklearn.compose import ColumnTransformer
        from sklearn.feature_extraction.text import CountVectorizer
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        from sklearn.svm import LinearSVC

        pre = ColumnTransformer(
            [
                ("text", CountVectorizer(), 0),
                ("amount", StandardScaler(), [1]),
            ]
        )
        svc = LinearSVC()
        return make_pipeline(pre, svc)

    def train(self, tx) -> bool:
        logger.info("Training classifier...")
        ys = []
        rows = []
        query = tx.query(models.Posting).filter(db.ne("transaction_id", None))
        for postings in transaction(query):
            for row, y in self._rows(postings):
                rows.append(row)
                ys.append(y)

        if len(rows) < 2:
            logger.warning("Insufficient training data")
            return False

        self.model.fit(rows, ys)
        logger.info("Training complete")
        return True

    def predict(self, posting: models.Posting):
        row = self._features(posting)
        y = self.model.predict([row])
        logger.debug("Predicting: %s => %s", posting, y)
        return self._decode_y(y)

    def save_model(self, path):
        import joblib

        joblib.dump(self.model, path)

    def _features(self, posting: models.Posting):
        text = " ".join([posting.payee or "", posting.description or ""])
        signed = posting.amount.is_signed()
        row = [text, signed]
        return row

    def _rows(self, postings):
        return []

    def _decode_y(self, y) -> Any:
        return None


class Model(BaseModel):
    def _rows(self, postings: list[models.Posting]):
        if len(postings) != 2:
            return
        for n in range(0, len(postings)):
            row = self._features(postings[n])
            accounts = " ".join(str(p.account_id) for i, p in enumerate(postings) if i != n)
            yield row, accounts

    def _decode_y(self, y):
        return [int(account_id) for account_id in y[0].split(" ")]


class Plugin(BasePlugin):
    def __init__(self, cfg: config.Config, imported_account_ids: Iterable[int] = ()):
        super().__init__(cfg, imported_account_ids)
        self.model = None

    def warm_up(self):
        import joblib  # noqa: F401
        import sklearn.compose  # noqa: F401
        import sklearn.feature_extraction.text  # noqa: F401
        import sklearn.pipeline  # noqa: F401
        import sklearn.svm  # noqa: F401

    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
    ):
        if len(postings) > 1:
            return
        posting = postings[0]

        if self.model is None:
            path = self.cfg.data / "ml-classifier.pickle"
            self.model = Model.load_or_train(path, tx)
            logger.debug("Loaded model: %s", path)
            if self.model is None:
                return

        accounts = self.model.predict(posting)
        if accounts == [posting.account_id]:
            # Don't predict circular transactions
            return

        external_accounts = set(account.id for account in tx.query(models.Account).filter_by(external=True))
        if set(accounts) & external_accounts:
            # Don't predict entries for externally synced accounts
            return

        postings = []
        for account_id in accounts:
            p = models.Posting(
                id=None,
                key=None,
                account_id=account_id,
                timestamp=posting.timestamp,
                payee=posting.payee,
                description=posting.description,
                amount=-posting.cost_amount,
                currency=posting.cost_currency,
                cost_amount=-posting.cost_amount,
                cost_currency=posting.cost_currency,
                pending=account_id in self.imported_account_ids,
            )
            postings.append(p)
        yield postings


def create(cfg: config.Config, imported_account_ids: Iterable[int]) -> Plugin:
    return Plugin(cfg, imported_account_ids)
