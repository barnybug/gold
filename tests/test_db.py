from datetime import datetime, timezone, UTC
from decimal import Decimal

import pytest

from gold import db
from gold import models


def test_adapt_decimal():
    assert db.adapt_decimal(Decimal("0.00000001")) == 1
    assert db.adapt_decimal(Decimal("0.01")) == 1_000_000
    assert db.adapt_decimal(Decimal("1.23")) == 123_000_000
    assert db.adapt_decimal(Decimal("-12.34")) == -1_234_000_000

    assert db.adapt_decimal(Decimal("123")) == 12_300_000_000
    assert db.adapt_decimal(Decimal("123.00")) == 12_300_000_000

    assert db.adapt_decimal(Decimal("3967.949985")) == 396_794_998_500
    assert db.adapt_decimal(Decimal("0.123456789")) == 12_345_679

    with pytest.raises(OverflowError):
        db.adapt_decimal(Decimal("123456789012"))


@pytest.mark.parametrize(
    ["value", "expected"],
    [
        # at least 2 decimal places
        ("0", "0.00"),
        ("0.01", "0.01"),
        ("1", "1.00"),
        ("1.2", "1.20"),
        ("-12.34", "-12.34"),
        ("200", "200.00"),
        # no more than needed
        ("0.0042", "0.0042"),
        ("-1.50000100", "-1.500001"),
        ("0.12345678", "0.12345678"),
        ("0.00000001", "0.00000001"),
    ],
)
def test_convert_decimal(value, expected):
    stored = str(db.adapt_decimal(Decimal(value))).encode()
    assert f"{db.convert_decimal(stored):f}" == expected


def test_schema_version(tmp_path):
    with db.connect(tmp_path).begin() as tx:
        db.create_schema(tx)
    db.connect(tmp_path)

    # Databases from before there were versions
    with db.connect(tmp_path).begin() as tx:
        tx.execute("PRAGMA user_version = 0")
    with pytest.raises(db.SchemaVersionError, match="gold journal rebuild"):
        db.connect(tmp_path)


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
