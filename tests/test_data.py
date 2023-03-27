from decimal import Decimal

from gold import data
from gold import db
from gold import models

from .helpers import sample_posting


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
