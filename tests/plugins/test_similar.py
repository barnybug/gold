from gold import db
from gold.plugins.similar import Plugin

from helpers import sample_accounts, sample_postings, sample_transaction


def test_similar(tmp_db: db.Connection):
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

        plugin = Plugin()
        results = list(plugin.predict(tx, unpaired, others_list))
        # similar to p2/p3
        assert len(results) == 1
        assert len(results[0]) == 1
        assert results[0][0].description == p2.description
