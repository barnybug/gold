from . import db


def fix_unbalanced(tx: db.Transaction):
    sql = """
UPDATE postings
SET transaction_id=NULL 
WHERE postings.transaction_id IN (SELECT transaction_id FROM postings GROUP BY transaction_id HAVING COUNT(1) = 1 and SUM(amount) != 0)
"""
    tx.execute(sql)
