from decimal import Decimal

from gold import config, db
from gold.plugins.pairings import Plugin

from helpers import sample_accounts, sample_postings


def test_one_one_pair(tmp_db: db.Connection, tmp_cfg: config.Config):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)
    p3 = p3._replace(cost_amount=-p1.cost_amount)
    unpaired = [p1]
    others_list = [[p2], [p3]]
    with tmp_db.begin() as tx:
        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # p1 and p3 should pair
        assert results == [[p3]]


def test_three_pair(tmp_db: db.Connection, tmp_cfg: config.Config):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)
    p2 = p2._replace(cost_amount=-p1.cost_amount + 1)
    p3 = p3._replace(cost_amount=Decimal(-1))
    unpaired = [p1]
    others_list = [[p2], [p3]]
    with tmp_db.begin() as tx:
        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # p1, p2 and p3 should pair
        assert results == [[p2, p3]]


def test_one_two_pair(tmp_db: db.Connection, tmp_cfg: config.Config):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)
    p2 = p2._replace(cost_amount=-p1.cost_amount + 1)
    p3 = p3._replace(cost_amount=Decimal(-1))
    unpaired = [p1]
    others_list = [[p2, p3]]
    with tmp_db.begin() as tx:
        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # p1, p2 and p3 should pair
        assert results == [[p2, p3]]


def test_two_one_pair(tmp_db: db.Connection, tmp_cfg: config.Config):
    (a1,) = sample_accounts(1, tmp_db)
    p1, p2, p3 = sample_postings(3, tmp_db, account_id=a1.id)
    p2 = p2._replace(cost_amount=-p1.cost_amount + 1)
    p3 = p3._replace(cost_amount=Decimal(-1))
    unpaired = [p1, p2]
    others_list = [[p3]]
    with tmp_db.begin() as tx:
        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # p1, p2 and p3 should pair
        assert results == [[p3]]
