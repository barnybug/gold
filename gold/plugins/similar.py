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
        sql = """
WITH balanced AS (SELECT transaction_id FROM postings GROUP BY transaction_id HAVING CAST(SUM(cost_amount) AS INT) = 0),
     similar AS (SELECT id, transaction_id FROM postings WHERE account_id=? AND payee=? AND description=?)
SELECT similar.id, similar.transaction_id FROM similar JOIN balanced ON similar.transaction_id=balanced.transaction_id
"""

        tx.execute(
            sql, [posting.account_id, posting.payee or "", posting.description or ""]
        )
        # q = (
        #     tx.query(models.Posting)
        #     .filter(
        #         db.eq("account_id", posting.account_id),
        #         db.eq("COALESCE(payee,'')", posting.payee or ""),
        #         db.eq("COALESCE(description,'')", posting.description or ""),
        #         db.ne("transaction_id", None),
        #     )
        #     .order_by("timestamp DESC")
        # )

        for id, transaction_id in tx:
            print("similar", id, transaction_id)
            # find others in this transaction
            postings = []
            others = tx.query(models.Posting).filter(
                db.eq("transaction_id", transaction_id),
                db.ne("id", id),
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
