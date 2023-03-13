from dataclasses import dataclass
from decimal import Decimal
import logging

from . import config
from . import db
from . import models
from . import utils
from . import output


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


@dataclass
class Proposal:
    kind: str
    postings: list[models.Posting]


def pairings(tx: db.Transaction):
    ret = []
    unmatched = []
    for posting in (
        tx.query(models.Posting).filter_by(transaction_id=None).order_by("date")
    ):
        matched = False
        for other in reversed(unmatched[-100:]):
            if (
                Decimal(other.amount) == Decimal(posting.amount).copy_negate()
                and other.currency == posting.currency
                and other.account_id != posting.account_id
            ):
                unmatched.remove(other)
                matched = True
                ret.append(Proposal("pairing", [posting, other]))
                break

        if not matched:
            unmatched.append(posting)

    return ret, unmatched


def load_plugin(name, tx):
    mod = __import__("gold.plugins.%s" % name, fromlist=["gold.plugins"])
    return mod.create(tx)


def proposals(cfg: config.Config, tx: db.Transaction):
    plugins = [load_plugin(name, tx) for name in cfg.balance.plugins]
    proposed, unmatched = pairings(tx)
    for posting in unmatched:
        account = tx.query(models.Account).lookup(id=posting.account_id)
        for plugin in plugins:
            for prediction in plugin.predict(tx, posting, account):
                proposed.append(Proposal("create", [posting] + prediction))

    return proposed


def balance():
    cfg = config.load()
    conn = db.connect()
    with conn.begin() as tx:
        proposed = proposals(cfg, tx)
        proposed.sort(key=lambda pr: min(p.date for p in pr.postings))

        def display(postings):
            fmt = "%s %s %-20s %-20s %-35s %s %8.02f"
            for p in postings:
                account = tx.query(models.Account).lookup(id=p.account_id)
                symbol = "+" if p.id is None else "<" if p.amount < 0 else ">"
                print(
                    fmt
                    % (
                        symbol,
                        p.date,
                        (p.payee or "")[:20],
                        (p.description or "")[:20],
                        account.name,
                        p.currency,
                        p.amount,
                    )
                )

        for proposal in proposed:
            p = proposal.postings[0]
            p2 = proposal.postings[1]
            display(proposal.postings)
            if proposal.kind == "create":
                account = tx.query(models.Account).lookup(id=p2.account_id)
                answer = utils.input_with_prefill("CREATE balancing posting? ", "yes")
                if answer == "edit":
                    account = prompt_account(tx, "balance in account? ", account)
                elif answer != "yes":
                    account = None
                if account:
                    create_balancing_entry(tx, p, account)
                    tx.commit()
                else:
                    print("Skipped")
            elif proposal.kind == "pairing":
                if (
                    utils.input_with_prefill("PAIR the matching postings? ", "yes")
                    == "yes"
                ):
                    link_postings(tx, proposal.postings)
                    tx.commit()
                else:
                    print("Skipped")
            print()


def prompt_account(tx: db.Transaction, prompt: str, account: models.Account):
    while True:
        answer = utils.input_with_prefill(prompt, account.name)
        if not answer:
            return None
        if answer == account.name:
            return account
        account = tx.query(models.Account).one(name=answer)
        if account:
            return account


def create_balancing_entry(
    tx: db.Transaction, posting: models.Posting, account: models.Account
):
    cfg = config.load()
    # create a transaction
    transaction = tx.insert(models.Transaction(id=None))
    balancing_posting = models.Posting(
        id=None,
        key=None,
        account_id=account.id,
        date=posting.date,
        payee=posting.payee,
        description=posting.description,
        amount=-Decimal(posting.amount),
        currency=posting.currency,
        cost_amount=None,
        cost_currency=None,
        transaction_id=transaction.id,
        txref=posting.txref,
        source_id=None,
    )

    # write to csv
    out = output.CSVOutput(cfg.documents, account.name)
    try:
        balancing_posting = out.write(tx, balancing_posting)
    finally:
        out.close()

    # create entry in postings
    balancing_posting = tx.insert(balancing_posting)
    logging.info("Created posting: %s", balancing_posting)

    # update original posting with transaction
    posting = posting._replace(transaction_id=transaction.id)
    tx.update(posting, ["transaction_id"])


def link_postings(tx: db.Transaction, postings: list[models.Posting]):
    cfg = config.load()
    # create a transaction
    transaction = tx.insert(models.Transaction(id=None))

    # update postings with transaction
    for posting in postings:
        posting = posting._replace(transaction_id=transaction.id)
        tx.update(posting, ["transaction_id"])
