import itertools
from pathlib import Path

from .. import config
from .. import db
from .. import models


def transaction(query):
    rows = query.order_by("transaction_id")
    for _, group in itertools.groupby(rows, lambda t: t.transaction_id):
        yield list(group)


class Plugin:
    def predict(
        self, tx: db.Transaction, posting: models.Posting, account: models.Account
    ):
        q = (
            tx.query(models.Posting)
            .filter(
                db.eq("account_id", posting.account_id),
                db.eq("COALESCE(payee,'')", posting.payee or ""),
                db.eq("COALESCE(description,'')", posting.description or ""),
                db.ne("transaction_id", None),
            )
            .order_by("timestamp DESC")
        )

        for similar in q:
            print("similar", similar)
            # find others in this transaction
            postings = []
            others = tx.query(models.Posting).filter(
                db.eq("transaction_id", similar.transaction_id),
                db.ne("id", similar.id),
            )
            others = list(others)
            print("others", others)
            for other in others:
                amount = -posting.amount if len(others) == 1 else other.amount
                p = models.Posting(
                    id=None,
                    key=None,
                    account_id=other.account_id,
                    timestamp=posting.timestamp,
                    payee=other.payee,
                    description=other.description,
                    amount=amount,
                    currency=other.currency,
                    cost_amount=amount,
                    cost_currency=other.cost_currency,
                )
                postings.append(p)
            return [postings]

        return []


def create(cfg: config.Config):
    plugin = Plugin()
    return plugin
