from datetime import datetime, timezone, UTC
from decimal import Decimal

from gold import db
from gold import models


def test_adapt_decimal():
    assert db.adapt_decimal(Decimal("0.01")) == 1
    assert db.adapt_decimal(Decimal("0.12")) == 12
    assert db.adapt_decimal(Decimal("1.00")) == 100
    assert db.adapt_decimal(Decimal("1.20")) == 120
    assert db.adapt_decimal(Decimal("1.23")) == 123
    assert db.adapt_decimal(Decimal("10.00")) == 1000
    assert db.adapt_decimal(Decimal("12.34")) == 1234

    assert db.adapt_decimal(Decimal("123")) == 12300
    assert db.adapt_decimal(Decimal("123.0")) == 12300
    assert db.adapt_decimal(Decimal("123.00")) == 12300

    assert db.adapt_decimal(Decimal("3967.949985")) == 396795


def test_convert_decimal():
    assert str(db.convert_decimal(b"1")) == "0.01"
    assert str(db.convert_decimal(b"12")) == "0.12"
    assert str(db.convert_decimal(b"100")) == "1.00"
    assert str(db.convert_decimal(b"120")) == "1.20"
    assert str(db.convert_decimal(b"1000")) == "10.00"
    assert str(db.convert_decimal(b"1234")) == "12.34"


def test_amount(tmp_db: db.Connection):
    with tmp_db.begin() as tx:
        account = tx.query(models.Account).lookup(name="Assets:Test")
        posting = models.Posting(
            id=None,
            timestamp=datetime(2023, 1, 2, 3, 4, 5),
            key=b"123",
            account_id=account.id,
            payee="Payee",
            description="Description",
            amount=Decimal("1.99"),
            currency="GBP",
            cost_amount=Decimal("3.59"),
            cost_currency="GBP",
            transaction_id=None,
            source_id=None,
        )
        x = tx.insert(posting)
        print(x)

    with tmp_db.begin() as tx:
        tx.execute("SELECT * FROM postings")
        assert tx.fetchall() == [
            (
                1,
                datetime(2023, 1, 2, 3, 4, 5, tzinfo=UTC),
                posting.key,
                account.id,
                None,
                posting.payee,
                posting.description,
                Decimal("1.99"),
                posting.currency,
                posting.cost_amount,
                posting.cost_currency,
                None,
                0,
            )
        ]

    print(tmp_db)


def test_lookup_separate_databases(tmp_path):
    for name in ("a", "b"):
        with db.connect(tmp_path / name).begin() as tx:
            db.create_schema(tx)
            account = tx.query(models.Account).lookup(name="Assets:Test")
            assert tx.query(models.Account).one(id=account.id) == account
            assert tx.query(models.Account).lookup(name="Assets:Test") == account


def test_lookup_after_rollback(tmp_db: db.Connection):
    tx = tmp_db.begin()
    tx.query(models.Account).lookup(name="Assets:Test")
    tx.rollback()
    account = tx.query(models.Account).lookup(name="Assets:Test")
    assert tx.query(models.Account).one(id=account.id) == account
