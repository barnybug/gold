from datetime import datetime
from decimal import Decimal

import pytest

from gold import data
from gold import db
from gold import models


@pytest.fixture
def tmp_journal(tmp_path):
    return data.Journal(tmp_path)


def sample_posting(seq: int):
    return models.Posting(
        id=None,
        timestamp=datetime(2023, seq, 2, 3, 4, 5),
        key=None,
        account_id=None,
        payee="Payee",
        description="Description %s" % seq,
        amount=Decimal("%s.99" % seq),
        currency="GBP",
        cost_amount=Decimal("%s.99" % seq),
        cost_currency="USD",
        transaction_id=None,
        source_id=None,
    )


def test_write(tmp_db: db.Connection, tmp_journal: data.Journal):
    with tmp_db.begin() as tx:
        entries = [
            data.AddPostingEntry(sample_posting(1), "Assets:Acme:Current", "yes"),
            data.AddPostingEntry(sample_posting(2), "Assets:Acme:Current", "yes"),
        ]
        tmp_journal.log(tx, entries, "Test entry", {})

        entries = [
            # Duplicate posting
            data.AddPostingEntry(sample_posting(1), "Assets:Acme:Current", None),
            data.AddPostingEntry(sample_posting(3), "Assets:Acme:Current", None),
        ]
        tmp_journal.log(tx, entries, "Test entry", {})

    assert len(list(tmp_journal)) == 2

    with tmp_db.begin() as tx:
        postings = list(tx.query(models.Posting))
        assert len(postings) == 3
        assert postings[0].transaction_id
        assert postings[0].transaction_id == postings[1].transaction_id
        assert postings[2].transaction_id is None
        assert sum(p.amount for p in postings) == Decimal("8.97")
