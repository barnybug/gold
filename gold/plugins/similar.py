from collections.abc import Iterable

from .. import config, db, models
from . import BasePlugin

# Postings in balanced transactions with the same account, payee and description as the posting
SIMILAR_SQL = """
WITH balanced AS (SELECT transaction_id FROM postings GROUP BY transaction_id HAVING CAST(SUM(cost_amount) AS INT) = 0)
SELECT similar.id, similar.transaction_id, similar.amount
  FROM postings similar
  JOIN balanced ON similar.transaction_id=balanced.transaction_id
  WHERE similar.account_id=? AND COALESCE(similar.payee, "")=? AND COALESCE(similar.description, "")=?
"""


class Plugin(BasePlugin):
    # Number of most recent similar transactions that must agree to balance automatically
    AUTO_MIN_MATCHES = 3

    def _similar(self, tx: db.Transaction, posting: models.Posting, order: str, order_params=(), limit: int = -1):
        params = [posting.account_id, posting.payee or "", posting.description or "", *order_params, limit]
        tx.execute(f"{SIMILAR_SQL} ORDER BY {order} LIMIT ?", params)
        # fetch all, as the cursor is reused by queries for each result
        rows = tx.fetchall()
        for id, transaction_id, amount in rows:
            others = list(
                tx.query(models.Posting).filter(
                    db.eq("transaction_id", transaction_id),
                    db.ne("id", id),
                )
            )
            yield amount, others

    def _posting(self, posting: models.Posting, other: models.Posting, amount, currency) -> models.Posting:
        return models.Posting(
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
        for _, others in self._similar(tx, posting, "ABS(similar.amount - ?)", [posting.amount]):
            if len(others) == 1:
                yield [self._posting(posting, others[0], -posting.cost_amount, others[0].cost_currency)]
            else:
                yield [self._posting(posting, other, other.amount, other.currency) for other in others]

    def auto(self, tx: db.Transaction, postings: list[models.Posting]) -> list[models.Posting] | None:
        """Balance against the same account as the most recent similar transactions, if they all agree.

        Only for a lone confirmed posting, where each of the recent similar transactions is a simple pair
        in the same direction against the same account, that is not an imported account (a transfer
        between imported accounts should be paired, not balanced).
        """
        if len(postings) != 1 or postings[0].pending:
            return None
        posting = postings[0]

        similar = list(self._similar(tx, posting, "similar.timestamp DESC", limit=self.AUTO_MIN_MATCHES))
        if len(similar) < self.AUTO_MIN_MATCHES:
            return None

        account_ids = set()
        for amount, others in similar:
            if len(others) != 1 or (amount < 0) != (posting.amount < 0):
                return None
            account_ids.add(others[0].account_id)
        if len(account_ids) != 1:
            return None

        other = similar[0][1][0]
        if other.account_id in self.imported_account_ids:
            return None
        return [self._posting(posting, other, -posting.cost_amount, posting.cost_currency)]


def create(cfg: config.Config, imported_account_ids: Iterable[int]) -> Plugin:
    return Plugin(cfg, imported_account_ids)
