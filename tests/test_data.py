import sqlite3
from decimal import Decimal

import pytest

from gold import checks
from gold import data
from gold import db
from gold import models

from helpers import sample_posting


def test_write(tmp_db: db.Connection, tmp_journal: data.Journal):
    with tmp_db.begin() as tx:
        entries = [
            data.AddPostingEntry(sample_posting(1), "Assets:Acme:Current", "yes"),
            data.AddPostingEntry(sample_posting(2), "Assets:Acme:Current", "yes"),
        ]
        tmp_journal.log(tx, entries, "Test entry", {})

        entries = [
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


def _posting_count(conn: db.Connection) -> int:
    with conn.begin() as tx:
        return len(list(tx.query(models.Posting)))


def test_write_failed_commit_leaves_nothing_behind(tmp_db: db.Connection, tmp_journal: data.Journal, monkeypatch):
    with tmp_db.begin() as tx:
        tmp_journal.log(tx, [data.AddPostingEntry(sample_posting(1), "Assets:Acme:Current", None)], "First", {})

    tx = tmp_db.begin()

    def locked():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tx, "commit", locked)
    entries = [data.AddPostingEntry(sample_posting(2), "Assets:Acme:Current", None)]
    with pytest.raises(sqlite3.OperationalError):
        tmp_journal.log(tx, entries, "Fails", {})

    # An unrelated commit on the shared connection must not persist the failed write
    with tmp_db.begin() as other:
        tmp_journal.log(other, [data.AddPostingEntry(sample_posting(3), "Assets:Acme:Current", None)], "Other", {})

    assert [log.description for log in tmp_journal] == ["First", "Other"]
    with tmp_db.begin() as tx:
        keys = {p.key for p in tx.query(models.Posting)}
    assert keys == {sample_posting(1).key, sample_posting(3).key}


def test_write_failed_apply_rolls_back(tmp_db: db.Connection, tmp_journal: data.Journal):
    with tmp_db.begin() as tx:
        tmp_journal.log(tx, [data.AddPostingEntry(sample_posting(1), "Assets:Acme:Current", None)], "First", {})

    # The new account and transaction are inserted before the duplicate key fails
    entries = [
        data.AddPostingEntry(sample_posting(2), "Assets:Acme:Savings", "yes"),
        data.AddPostingEntry(sample_posting(1), "Assets:Acme:Savings", "yes"),
    ]
    with pytest.raises(db.DBError), tmp_db.begin() as tx:
        tmp_journal.log(tx, entries, "Duplicate", {})

    with tmp_db.begin() as tx:
        tmp_journal.log(tx, [data.AddPostingEntry(sample_posting(3), "Assets:Acme:Current", None)], "Other", {})

    assert [log.description for log in tmp_journal] == ["First", "Other"]
    assert _posting_count(tmp_db) == 2
    with tmp_db.begin() as tx:
        assert tx.query(models.Account).first(name="Assets:Acme:Savings") is None
        assert list(tx.query(models.Transaction)) == []


def test_transaction_rolls_back_on_exception(tmp_db: db.Connection):
    with pytest.raises(RuntimeError), tmp_db.begin() as tx:
        tx.insert(models.Account(id=None, name="Assets:Rollback", opened=None, closed=None, external=False))
        raise RuntimeError()

    with tmp_db.begin() as tx:
        assert tx.query(models.Account).first(name="Assets:Rollback") is None


def test_fractional_shares_and_costs(tmp_db: db.Connection, tmp_journal: data.Journal):
    """Quantities of shares are exact, but money is rounded to the penny so both sides balance"""
    cost = Decimal("9.996543")  # quantity * unit price
    asset = sample_posting(1)._replace(
        amount=Decimal("0.00423456"), currency="ACME", cost_amount=cost, cost_currency="GBP"
    )
    cash = sample_posting(2)._replace(
        amount=Decimal("-10.00"), currency="GBP", cost_amount=Decimal("-10.00"), cost_currency="GBP"
    )
    assertion = models.Assertion(None, asset.timestamp, None, asset.amount, asset.currency)
    with tmp_db.begin() as tx:
        entries = [
            data.AddPostingEntry(asset, "Assets:Broker", "yes"),
            data.AddPostingEntry(cash, "Assets:Broker", "yes"),
            data.AddAssertionEntry(assertion, "Assets:Broker"),
        ]
        tmp_journal.log(tx, entries, "Buy", {})

    with tmp_db.begin() as tx:
        stored = tx.query(models.Posting).one(key=asset.key)
        assert (stored.amount, stored.cost_amount) == (asset.amount, Decimal("10.00"))
        assert tx.query(models.Assertion).one().amount == asset.amount
        assert checks.integrity(tx)

        updates = {"amount": Decimal("0.00423457"), "cost_amount": Decimal("10.001")}
        tmp_journal.log(tx, [data.UpdatePostingEntry(asset.key, updates)], "Edit", {})
        stored = tx.query(models.Posting).one(key=asset.key)
        assert (stored.amount, stored.cost_amount) == (Decimal("0.00423457"), Decimal("10.00"))

    # The journal keeps the original
    assert next(iter(tmp_journal)).entries[0].posting.cost_amount == cost
