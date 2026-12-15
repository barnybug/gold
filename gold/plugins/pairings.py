import itertools
from collections.abc import Iterable
from datetime import timedelta

from .. import config
from .. import db
from .. import models
from .. import utils
from . import BasePlugin


def transaction(query):
    rows = query.order_by("transaction_id")
    for _, group in itertools.groupby(rows, lambda t: t.transaction_id):
        yield list(group)


class Plugin(BasePlugin):
    WINDOW = 14  # days
    LIMIT = 5

    def predict(
        self,
        tx: db.Transaction,
        postings: list[models.Posting],
        others_list: list[list[models.Posting]],
    ):
        amount = utils.sum_cost_amount(postings).copy_negate()
        # TODO currency
        earliest = min(p.timestamp for p in postings) - timedelta(days=self.WINDOW)
        latest = max(p.timestamp for p in postings) + timedelta(days=self.WINDOW)
        candidates = [
            (others, utils.sum_cost_amount(others))
            for others in others_list
            if earliest <= others[0].timestamp <= latest
        ]
        seen = set()
        for n in range(1, min(len(candidates), self.LIMIT) + 1):
            for combination in itertools.combinations(candidates, n):
                values = tuple(value for _, value in combination)
                if values in seen:  # Avoid producing duplicate solutions with multiple identical transactions
                    continue
                seen.add(values)
                total = sum(values)
                if total == amount:
                    # flatten list of lists
                    yield [p for c, _ in combination for p in c]

        return []


def create(cfg: config.Config, imported_account_ids: Iterable[int]) -> Plugin:
    return Plugin(cfg, imported_account_ids)
