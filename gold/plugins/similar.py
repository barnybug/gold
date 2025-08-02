import itertools

from .. import config, db, models


def transaction(query):
    rows = query.order_by("transaction_id")
    for _, group in itertools.groupby(rows, lambda t: t.transaction_id):
        yield list(group)


class Plugin:
    imported_account_ids = []

    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
    ):
        if len(postings) > 1:  # TODO: for > 1
            return
        posting = postings[0]

        # Find existing balanced transactions containing similar entries
        sql = """
WITH balanced AS (SELECT transaction_id FROM postings GROUP BY transaction_id HAVING CAST(SUM(cost_amount) AS INT) = 0),
        similar AS (
            SELECT id, transaction_id, amount FROM postings
            WHERE account_id=? AND COALESCE(payee, "")=? AND COALESCE(description, "")=?
        )
SELECT similar.id, similar.transaction_id
  FROM similar
  JOIN balanced ON similar.transaction_id=balanced.transaction_id
  ORDER BY ABS(similar.amount - ?)
"""
        tx.execute(
            sql,
            [
                posting.account_id,
                posting.payee or "",
                posting.description or "",
                posting.amount,
            ],
        )
        for id, transaction_id in tx:
            # find others in this transaction
            postings = []
            others = tx.query(models.Posting).filter(
                db.eq("transaction_id", transaction_id),
                db.ne("id", id),
            )
            others = list(others)
            for other in others:
                amount = -posting.cost_amount if len(others) == 1 else other.amount
                currency = other.cost_currency if len(others) == 1 else other.currency
                p = models.Posting(
                    id=None,
                    key=None,
                    account_id=other.account_id,
                    timestamp=posting.timestamp,
                    payee=other.payee,
                    description=other.description,
                    amount=amount,
                    currency=currency,
                    cost_amount=amount,
                    cost_currency=currency,
                    pending=other.account_id in self.imported_account_ids,
                )
                postings.append(p)
            yield postings


def create(cfg: config.Config):
    plugin = Plugin()
    return plugin
