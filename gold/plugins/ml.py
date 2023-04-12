import itertools
from pathlib import Path

import joblib

from sklearn.compose import ColumnTransformer
from sklearn.pipeline import make_pipeline
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.preprocessing import StandardScaler
from sklearn.svm import LinearSVC

from .. import config
from .. import db
from .. import models


def transaction(query):
    rows = query.order_by("transaction_id")
    for _, group in itertools.groupby(rows, lambda t: t.transaction_id):
        yield list(group)


class Plugin:
    def __init__(self, cfg: config.Config):
        self.model_path = cfg.data / "classifier.pickle"
        self.model = None

    def _features(self, posting: models.Posting):
        text = " ".join([posting.payee or "", posting.description or ""])
        row = [text, posting.amount.is_signed()]
        return row

    def load_or_train(self, tx):
        if self.model_path.exists():
            self.model = joblib.load(self.model_path)
            return

        self.train(tx)
        self.save_model()

    def save_model(self):
        if self.model:
            joblib.dump(self.model, self.model_path)

    def train(self, tx):
        print("Training classifier...", end="", flush=True)
        pre = ColumnTransformer(
            [
                ("text", CountVectorizer(), 0),
                ("amount", StandardScaler(), [1]),
            ]
        )
        svc = LinearSVC()
        model = make_pipeline(pre, svc)

        y = []
        rows = []
        query = tx.query(models.Posting).filter(db.ne("transaction_id", None))
        for postings in transaction(query):
            if len(postings) != 2:
                continue
            for n in range(0, len(postings)):
                row = self._features(postings[n])
                rows.append(row)
                accounts = " ".join(
                    str(p.account_id) for i, p in enumerate(postings) if i != n
                )
                y.append(accounts)

        if len(rows) < 2:
            print("insufficient training data")
            self.model = None
            return

        model.fit(rows, y)
        self.model = model
        print("done")

    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
    ):
        if len(postings) > 1:  # TODO: for > 1
            return
        posting = postings[0]

        if self.model is None:
            self.load_or_train(tx)
            if self.model is None:
                return

        row = self._features(posting)
        (accounts,) = self.model.predict([row])
        accounts = [int(a) for a in accounts.split(" ")]
        if accounts == [posting.account_id]:
            # Don't predict circular transactions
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
                amount=-posting.amount,
                currency=posting.currency,
                cost_amount=-posting.cost_amount,
                cost_currency=posting.cost_currency,
            )
            postings.append(p)
        yield postings


def create(cfg: config.Config):
    plugin = Plugin(cfg)
    return plugin
