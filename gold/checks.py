from . import db


def _check(tx: db.Transaction, description: str, sql: str):
    tx.execute(sql)
    rows = tx.fetchall()
    if not rows:
        print(f"GOOD: {description}")
        return
    print(f"FAILED: {description}")
    for row in rows:
        print(f"{description} id: {row[0]}")


def integrity(tx: db.Transaction):
    _check(
        tx,
        "postings-accounts",
        """
SELECT p.id
FROM postings p
LEFT JOIN accounts a
ON p.account_id=a.id
WHERE a.id IS NULL
""",
    )

    _check(
        tx,
        "postings-transactions",
        """
SELECT p.id
FROM postings p
LEFT JOIN transactions t
ON p.transaction_id=t.id
WHERE p.transaction_id IS NOT NULL AND t.id IS NULL
""",
    )

    _check(
        tx,
        "postings balance",
        """
SELECT transaction_id
FROM postings
GROUP BY transaction_id
HAVING CAST(SUM(cost_amount) AS INT) != 0
""",
    )


def fix_unbalanced(tx: db.Transaction):
    sql = """
UPDATE postings
SET transaction_id=NULL 
WHERE postings.transaction_id IN (SELECT transaction_id FROM postings GROUP BY transaction_id HAVING COUNT(1) = 1 and SUM(amount) != 0)
"""
    tx.execute(sql)
