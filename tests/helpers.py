from datetime import datetime
from decimal import Decimal
from collections.abc import Iterable

from gold import data
from gold import db
from gold import models


def sample_posting(seq: int, **kwargs) -> models.Posting:
    p = models.Posting(
        id=None,
        timestamp=datetime(2023, 1, 2, 3, 4, seq),
        key=data.hash_key(str(seq)),
        account_id=None,
        payee="Payee",
        description=f"Description {seq}",
        amount=Decimal(f"{seq}.99"),
        currency="GBP",
        cost_amount=Decimal(f"{seq}.99"),
        cost_currency="USD",
        transaction_id=None,
        source_id=None,
    )
    if kwargs:
        p = p._replace(**kwargs)
    return p


def sample_postings(seq: int, tmp_db, **kwargs) -> Iterable[models.Posting]:
    with tmp_db.begin() as tx:
        for i in range(seq):
            p = sample_posting(i, **kwargs)
            yield tx.insert(p._replace(key=data.unique_key()))


def sample_accounts(seq: int, tmp_db) -> Iterable[models.Account]:
    with tmp_db.begin() as tx:
        for i in range(seq):
            a = models.Account(id=None, name="Assets:Account%d" % i)
            yield tx.insert(a)


def sample_transaction(tmp_db: db.Connection, *postings):
    with tmp_db.begin() as tx:
        transaction = tx.insert(models.Transaction(id=None))
        for p in postings:
            p = p._replace(transaction_id=transaction.id)
            tx.update(p, ["transaction_id"])
            yield tx.query(models.Posting).one(id=p.id)


def sample_balanced_transaction(tmp_db: db.Connection, **kwargs):
    p1, p2 = sample_postings(2, tmp_db, **kwargs)
    with tmp_db.begin():
        p1 = p1._replace(cost_amount=Decimal(2))
        p2 = p2._replace(cost_amount=-Decimal(2))
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    return p1, p2
