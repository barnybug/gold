from datetime import datetime
from decimal import Decimal

from gold import config, db
from gold.plugins.similar import Plugin

from helpers import sample_accounts, sample_postings, sample_transaction


def test_similar(tmp_db: db.Connection, tmp_cfg: config.Config):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)

    unpaired = [p1]
    others_list = []
    with tmp_db.begin() as tx:
        # must be committed to db
        p3 = p3._replace(description=p1.description, cost_amount=-p2.cost_amount)
        tx.update(p3)
        tx.commit()
        p2, p3 = sample_transaction(tmp_db, p2, p3)

        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # similar to p2/p3
        assert len(results) == 1
        assert len(results[0]) == 1
        assert results[0][0].description == p2.description


def interest_history(tmp_db: db.Connection, bank, income, amounts, income_ids=None):
    """Balanced transactions of interest into bank from income, one per amount."""
    for i, amount in enumerate(amounts):
        income_id = income_ids[i] if income_ids else income.id
        (p1,) = sample_postings(1, tmp_db, account_id=bank.id, payee="Bank", description="Interest")
        (p2,) = sample_postings(1, tmp_db, account_id=income_id, payee="Bank", description="Interest")
        with tmp_db.begin() as tx:
            p1 = p1._replace(timestamp=datetime(2023, i + 1, 1), amount=amount, cost_amount=amount)
            p2 = p2._replace(timestamp=datetime(2023, i + 1, 1), amount=-amount, cost_amount=-amount)
            tx.update(p1)
            tx.update(p2)
        list(sample_transaction(tmp_db, p1, p2))


def new_interest(tmp_db: db.Connection, bank, amount=Decimal("4.56"), **kwargs):
    (p,) = sample_postings(
        1, tmp_db, account_id=bank.id, payee="Bank", description="Interest", amount=amount, cost_amount=amount, **kwargs
    )
    return p


def test_auto(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income = sample_accounts(2, tmp_db)
    interest_history(tmp_db, bank, income, [Decimal("1.23"), Decimal("2.34"), Decimal("3.45")])
    p = new_interest(tmp_db, bank)

    with tmp_db.begin() as tx:
        result = Plugin(tmp_cfg).auto(tx, [p])
    assert result is not None
    assert len(result) == 1
    assert result[0].account_id == income.id
    assert result[0].amount == Decimal("-4.56")
    assert result[0].cost_amount == Decimal("-4.56")
    assert result[0].timestamp == p.timestamp


def test_auto_too_few(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income = sample_accounts(2, tmp_db)
    interest_history(tmp_db, bank, income, [Decimal("1.23"), Decimal("2.34")])
    p = new_interest(tmp_db, bank)

    with tmp_db.begin() as tx:
        assert Plugin(tmp_cfg).auto(tx, [p]) is None


def test_auto_disagreeing_accounts(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income, other = sample_accounts(3, tmp_db)
    amounts = [Decimal("1.23"), Decimal("2.34"), Decimal("3.45")]
    interest_history(tmp_db, bank, income, amounts, income_ids=[income.id, other.id, income.id])
    p = new_interest(tmp_db, bank)

    with tmp_db.begin() as tx:
        assert Plugin(tmp_cfg).auto(tx, [p]) is None


def test_auto_uses_most_recent(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income, other = sample_accounts(3, tmp_db)
    amounts = [Decimal("1.23"), Decimal("2.34"), Decimal("3.45"), Decimal("4.56")]
    interest_history(tmp_db, bank, income, amounts, income_ids=[other.id, income.id, income.id, income.id])
    p = new_interest(tmp_db, bank)

    with tmp_db.begin() as tx:
        result = Plugin(tmp_cfg).auto(tx, [p])
    assert result is not None
    assert result[0].account_id == income.id


def test_auto_opposite_sign(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income = sample_accounts(2, tmp_db)
    interest_history(tmp_db, bank, income, [Decimal("1.23"), Decimal("2.34"), Decimal("3.45")])
    p = new_interest(tmp_db, bank, amount=Decimal("-4.56"))

    with tmp_db.begin() as tx:
        assert Plugin(tmp_cfg).auto(tx, [p]) is None


def test_auto_pending(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, income = sample_accounts(2, tmp_db)
    interest_history(tmp_db, bank, income, [Decimal("1.23"), Decimal("2.34"), Decimal("3.45")])
    p = new_interest(tmp_db, bank, pending=True)

    with tmp_db.begin() as tx:
        assert Plugin(tmp_cfg).auto(tx, [p]) is None


def test_auto_imported_account(tmp_db: db.Connection, tmp_cfg: config.Config):
    bank, savings = sample_accounts(2, tmp_db)
    interest_history(tmp_db, bank, savings, [Decimal("1.23"), Decimal("2.34"), Decimal("3.45")])
    p = new_interest(tmp_db, bank)

    plugin = Plugin(tmp_cfg, imported_account_ids=[bank.id, savings.id])
    with tmp_db.begin() as tx:
        assert plugin.auto(tx, [p]) is None
