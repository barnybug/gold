from . import config
from . import db

def reconcile():
    conn = db.connect()
    with conn.begin() as tx:
        # Perform reconciliation account by account
        for account in tx.query(db.Account):
            print(account.name)
            with conn.begin() as tx:
                for posting in tx.query(db.Posting).filter_by(account_id=account.id):
                    print(".", end="")
