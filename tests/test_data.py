from datetime import datetime
from decimal import Decimal

import pytest

from gold import data
from gold import db
from gold import models


@pytest.fixture
def tmp_db(tmp_path):
    conn = db.connect(tmp_path / "gold.db")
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


def test_write(tmp_path, tmp_db: db.Connection):
    with tmp_db.begin() as tx:
        account = tx.insert(models.Account(id=None, name="Assets:Acme:Current"))
        for i in range(1, 4):
            with data.Storage(tmp_path) as storage:
                posting = sample_posting(account, i)
                result = storage.write(tx, posting, account, set())
                assert result

        with data.Storage(tmp_path) as storage:
            posting = sample_posting(account, 3)  # dup
            result = storage.write(tx, posting, account, set())
            assert not result

    acme_path = tmp_path / "Assets/Acme/Current/2023.csv"
    assert acme_path.exists()
    assert (
        acme_path.read_text()
        == """id,transaction_id,date,payee,description,amount,currency,cost_amount,cost_currency,balance,balance_currency
1,,2023-01-02 03:04:05,Payee,Description 1,1.99,GBP,,,,
2,,2023-02-02 03:04:05,Payee,Description 2,2.99,GBP,,,,
3,,2023-03-02 03:04:05,Payee,Description 3,3.99,GBP,,,,
"""
    )

    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting))
        assert len(postings) == 3
        assert sum(p.amount for p in postings) == Decimal("8.97")


def test_update(tmp_path, tmp_db):
    postings = []
    with tmp_db.begin() as tx:
        account = tx.insert(models.Account(id=None, name="Assets:Acme:Current"))
        for i in range(1, 4):
            with data.Storage(tmp_path) as storage:
                posting = sample_posting(account, i)
                result = storage.write(tx, posting, account, set())
                postings.append(result)

        transaction = tx.insert(models.Transaction(id=None))
        with data.Storage(tmp_path) as storage:
            posting = postings[1]._replace(
                transaction_id=transaction.id, amount=Decimal("4.99")
            )
            storage.update(tx, posting, account)

            posting = postings[2]._replace(
                transaction_id=transaction.id,
            )
            storage.update(tx, posting, account)

    acme_path = tmp_path / "Assets/Acme/Current/2023.csv"
    assert acme_path.exists()
    assert (
        acme_path.read_text()
        == """id,transaction_id,date,payee,description,amount,currency,cost_amount,cost_currency,balance,balance_currency
1,,2023-01-02 03:04:05,Payee,Description 1,1.99,GBP,,,,
2,1,2023-02-02 03:04:05,Payee,Description 2,4.99,GBP,,,,
3,1,2023-03-02 03:04:05,Payee,Description 3,3.99,GBP,,,,
"""
    )

    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting))
        assert len(postings) == 3
        assert [p.transaction_id for p in postings] == [None, 1, 1]
