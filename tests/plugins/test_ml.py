from decimal import Decimal

from gold import config
from gold import db
from gold.plugins.ml import Plugin

from helpers import sample_accounts, sample_postings, sample_balanced_transaction


def test_ml(tmp_cfg: config.Config, tmp_db: db.Connection):
    a1, a2, a3 = sample_accounts(3, tmp_db)
    (p1,) = sample_postings(1, tmp_db, account_id=a1.id)

    sample_balanced_transaction(tmp_db, account_id=a2.id, description="Something else")
    sample_balanced_transaction(tmp_db, account_id=a3.id, description="Description 2")

    unpaired = [p1]
    others_list = []
    with tmp_db.begin() as tx:
        plugin = Plugin(tmp_cfg)
        results = list(plugin.predict(tx, unpaired, others_list))
        # TODO: should ML also fill out payee/description from matching
        assert len(results) == 1
        assert results[0][0].account_id == a3.id
