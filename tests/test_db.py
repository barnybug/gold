from datetime import datetime
from decimal import Decimal

from gold import db
from gold import models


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
            cost_amount=Decimal("3.5953"),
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
                datetime(2023, 1, 2, 3, 4, 5),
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
            )
        ]

    print(tmp_db)
