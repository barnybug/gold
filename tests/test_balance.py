from gold import config
from gold import data
from gold import db
from gold import models
from gold.balancing import apply_postings_changes, auto_balance, pending_transactions
from gold.plugins import BasePlugin

from helpers import sample_accounts, sample_posting, sample_postings, sample_transaction


def test_apply_pair(tmp_db: db.Connection, tmp_journal: data.Journal):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=a1.id)
    old = [p1, p2]
    new = [p1, p2]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(id=p1.id)
        p2 = tx.query(models.Posting).one(id=p2.id)

        assert p1.transaction_id
        assert p1.transaction_id == p2.transaction_id
        assert tx.query(models.Posting).count() == 2


def test_apply_balance(tmp_db: db.Connection, tmp_journal: data.Journal):
    a1, a2 = sample_accounts(2, tmp_db)
    (p1,) = sample_postings(1, tmp_db, account_id=a1.id)
    p2 = sample_posting(2, account_id=a2.id)
    old = [p1]
    new = [p1, p2]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(id=p1.id)
        p2 = tx.query(models.Posting).one(account_id=a2.id)

        assert p1.transaction_id
        assert p1.transaction_id == p2.transaction_id
        assert tx.query(models.Posting).count() == 2


def test_apply_new(tmp_db: db.Connection, tmp_journal: data.Journal):
    a1, a2 = sample_accounts(2, tmp_db)
    p1 = sample_posting(1, account_id=a1.id)
    p2 = sample_posting(2, account_id=a2.id)
    old = [p1]
    new = [p1, p2]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(account_id=a1.id)
        p2 = tx.query(models.Posting).one(account_id=a2.id)

        assert p1.transaction_id
        assert p1.transaction_id == p2.transaction_id
        assert tx.query(models.Posting).count() == 2


def test_apply_change_account(tmp_db: db.Connection, tmp_journal: data.Journal):
    a1, a2 = sample_accounts(2, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=a1.id)
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    old = [p1, p2]
    new = [p1, p2._replace(account_id=a2.id)]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p2 = tx.query(models.Posting).one(id=p2.id)
        assert p2.account_id == a2.id

        assert tx.query(models.Posting).count() == 2
        assert tx.query(models.Account).count() == 2


def test_apply_change_description(tmp_db: db.Connection, tmp_journal: data.Journal):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=a1.id)
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    old = [p1, p2]
    new = [p1, p2._replace(description="New description")]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p2 = tx.query(models.Posting).one(id=p2.id)
        assert p2.description == "New description"
        assert p1.transaction_id == p2.transaction_id


def test_apply_add_to_transaction(tmp_db: db.Connection, tmp_journal: data.Journal):
    """Adding a new entry to an existing transaction"""
    (a1, a2) = sample_accounts(2, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=a1.id)
    p3 = sample_posting(3, account_id=a2.id)
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    transaction_id = p1.transaction_id
    old = [p1, p2]
    new = [p1, p2, p3]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(id=p1.id)
        p2 = tx.query(models.Posting).one(id=p2.id)
        p3 = tx.query(models.Posting).one(account_id=a2.id)
        assert p1.transaction_id == transaction_id
        assert p2.transaction_id == transaction_id
        assert p3.transaction_id == transaction_id


def test_apply_merge_transactions(tmp_db: db.Connection, tmp_journal: data.Journal):
    """Merge two transactions"""
    (a1, a2) = sample_accounts(2, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    (p3,) = sample_transaction(tmp_db, p3)
    transaction_id = p1.transaction_id
    old = [p1, p2, p3]
    new = [p1, p2, p3]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(id=p1.id)
        p2 = tx.query(models.Posting).one(id=p2.id)
        p3 = tx.query(models.Posting).one(id=p3.id)
        assert p1.transaction_id == transaction_id
        assert p2.transaction_id == transaction_id
        assert p3.transaction_id == transaction_id


def test_apply_remove(tmp_db: db.Connection, tmp_journal: data.Journal):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=a1.id)
    p1, p2 = sample_transaction(tmp_db, p1, p2)
    old = [p1, p2]
    new = [p1]
    with tmp_db.begin() as tx:
        apply_postings_changes(tx, tmp_journal, old, new)

    with tmp_db.begin() as tx:
        p2 = tx.query(models.Posting).first(id=p2.id)
        assert p2 is None


def test_auto_balance(tmp_db: db.Connection, tmp_journal: data.Journal, tmp_cfg: config.Config):
    bank, income = sample_accounts(2, tmp_db)
    p1, p2 = sample_postings(2, tmp_db, account_id=bank.id)
    p3 = sample_posting(3, account_id=income.id)

    class Auto(BasePlugin):
        def predict(self, tx, postings, others_list):
            yield from ()

        def auto(self, tx, postings):
            if postings[0].id == p1.id:
                return [p3._replace(amount=-p1.cost_amount, cost_amount=-p1.cost_amount)]
            return None

    with tmp_db.begin() as tx:
        assert auto_balance(tx, tmp_journal, [Auto(tmp_cfg)]) == 1

    with tmp_db.begin() as tx:
        p1 = tx.query(models.Posting).one(id=p1.id)
        p2 = tx.query(models.Posting).one(id=p2.id)
        p3 = tx.query(models.Posting).one(account_id=income.id)
        assert p1.transaction_id
        assert p1.transaction_id == p3.transaction_id
        assert p2.transaction_id is None
        assert pending_transactions(tx) == [[p2]]

    (log,) = tmp_journal
    assert log.source == {"auto": "test_balance"}
    assert log.description.startswith("Auto ")


def test_auto_balance_exclude(tmp_db: db.Connection, tmp_journal: data.Journal, tmp_cfg: config.Config):
    (bank, income) = sample_accounts(2, tmp_db)
    (p1,) = sample_postings(1, tmp_db, account_id=bank.id)

    class Auto(BasePlugin):
        def predict(self, tx, postings, others_list):
            yield from ()

        def auto(self, tx, postings):
            return [sample_posting(2, account_id=income.id, amount=-p1.cost_amount, cost_amount=-p1.cost_amount)]

    with tmp_db.begin() as tx:
        assert auto_balance(tx, tmp_journal, [Auto(tmp_cfg)], exclude={p1.id}) == 0
        assert [[p.id for p in ps] for ps in pending_transactions(tx)] == [[p1.id]]
