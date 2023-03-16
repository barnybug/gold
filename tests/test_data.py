from datetime import datetime
from decimal import Decimal

import pytest

from gold import data
from gold import db
from gold import models


@pytest.fixture
def tmp_db(tmp_path):
    conn = db.connect(tmp_path)
    with conn.begin() as tx:
        db.create_schema(tx)
    return conn


def sample_posting(account: models.Account, seq: int):
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id,
        date=datetime(2023, seq, 2, 3, 4, 5),
        payee="Payee",
        description="Description %s" % seq,
        amount=Decimal("%s.99" % seq),
        currency="GBP",
        cost_amount=None,
        cost_currency=None,
        transaction_id=None,
        source_id=None,
    )


def test_write(tmp_db: db.Connection):
    with tmp_db.begin() as tx, data.Storage() as storage:
        account = tx.insert(models.Account(id=None, name="Assets:Acme:Current"))
        for i in range(1, 4):
            posting = sample_posting(account, i)
            result = storage.write(tx, posting, account, set())
            assert result

        posting = sample_posting(account, 3)  # dup
        result = storage.write(tx, posting, account, set())
        assert not result

    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting))
        assert len(postings) == 3
        assert sum(p.amount for p in postings) == Decimal("8.97")


def test_update(tmp_db):
    postings = []
    with tmp_db.begin() as tx, data.Storage() as storage:
        account = tx.insert(models.Account(id=None, name="Assets:Acme:Current"))
        for i in range(1, 4):
            posting = sample_posting(account, i)
            result = storage.write(tx, posting, account, set())
            postings.append(result)

        transaction = tx.insert(models.Transaction(id=None))
        posting = postings[1]._replace(
            transaction_id=transaction.id,
        )
        storage.update(tx, posting, account)

        posting = postings[2]._replace(
            transaction_id=transaction.id,
        )
        storage.update(tx, posting, account)

    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting))
        assert len(postings) == 3
        assert [p.transaction_id for p in postings] == [None, 1, 1]
