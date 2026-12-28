from . import db


def _check(tx: db.Transaction, description: str, sql: str) -> bool:
    tx.execute(sql)
    rows = tx.fetchall()
    if not rows:
        print(f"GOOD: {description}")
        return True
    print(f"FAILED: {description}")
    for row in rows:
        row = " ".join(map(str, row))
        print(f"{description}: {row}")
    return False


def _count(tx: db.Transaction, table: str):
    sql = f"SELECT COUNT(1) FROM {table}"  # noqa: S608
    tx.execute(sql)
    return tx.fetchone()[0]


def integrity(tx: db.Transaction) -> bool:
    """Print the result of each check, returning whether they all passed."""
    ok = True
    ok &= _check(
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

    ok &= _check(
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

    ok &= _check(
        tx,
        "transactions balance",
        """
SELECT transaction_id
FROM postings
WHERE transaction_id IS NOT NULL
GROUP BY transaction_id
HAVING CAST(SUM(cost_amount) AS INT) != 0
""",
    )

    ok &= _check(
        tx,
        "postings pre opened accounts",
        """
SELECT p.id, p.timestamp, a.opened, a.name
FROM postings p
JOIN accounts a
ON p.account_id=a.id
WHERE a.opened IS NOT NULL AND p.timestamp < a.opened
""",
    )

    ok &= _check(
        tx,
        "postings post closed accounts",
        """
SELECT a.name, p.id, p.timestamp, p.payee, p.description, p.amount
FROM postings p
JOIN accounts a
ON p.account_id=a.id
WHERE a.closed IS NOT NULL AND p.timestamp > a.closed
""",
    )

    ok &= _check(
        tx,
        "zero closing balance on Assets and Liabilities accounts",
        """
SELECT a.name, SUM(p.amount) AS "total [decimalint]", p.currency
FROM postings p
JOIN accounts a
ON p.account_id=a.id
WHERE a.closed IS NOT NULL AND (a.name LIKE "Assets:%" OR a.name LIKE "Liabilities:%")
GROUP BY a.id, p.currency
HAVING SUM(p.amount) != 0
""",
    )

    postings = _count(tx, "postings")
    transactions = _count(tx, "transactions")
    accounts = _count(tx, "accounts")
    print(f"{postings} postings, {transactions} transactions, {accounts} accounts")
    return ok


def fix_unbalanced(tx: db.Transaction):
    sql = """
UPDATE postings
SET transaction_id=NULL
WHERE postings.transaction_id IN (SELECT transaction_id
FROM postings
GROUP BY transaction_id
HAVING COUNT(1) = 1 AND SUM(amount) != 0)
"""
    tx.execute(sql)
