from collections import Counter, deque
from decimal import Decimal

from . import db
from . import models


def process_posting(tx, account, posting, counts):
    # Find similar unreconciled postings in other accounts
    others = tx.query(models.Posting).filter(
        db.ne("account_id", account.id),
        db.eq("amount", Decimal(posting.amount).copy_negate()),
        db.eq("date", posting.date),
    )
    others = list(others)
    counts[len(others)] += 1
    return len(others)
    # Don't reconcile with same account
    # if len(others) == 1:
    #     other = others[0]
    #     # account = tx.query(models.Account).lookup(id=posting.account_id)
    #     # account2 = tx.query(models.Account).lookup(id=other.account_id)
    #     # print(account.name, account2.name)
    # elif len(others) == 0:
    #     print(posting.date, posting.description, posting.amount)


def reconcile():
    counts = Counter()
    conn = db.connect()
    with conn.begin() as tx:
        window = []
        for posting in (
            tx.query(models.Posting).filter_by(transaction_id=None).order_by("date")
        ):
            matched = False
            for other in reversed(window[-100:]):
                if (
                    Decimal(other.amount) == Decimal(posting.amount).copy_negate()
                    and other.account_id != posting.account_id
                ):
                    # print(posting.date, posting.description, posting.amount, other.date, other.description, other.amount)
                    window.remove(other)
                    counts[2] += 2
                    matched = True
                    break

            if not matched:
                window.append(posting)
            # with conn.begin() as tx:
            #     process_posting(tx, account, posting, counts)

        counts[1] += len(window)
    by_account = Counter()
    for w in window:
        account = tx.query(models.Account).lookup(id=w.account_id)
        print(account.name, w.date, w.description, w.amount)
        by_account[account.name] += 1
    print(by_account)
    print(counts)
