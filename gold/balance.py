import base64
from dataclasses import dataclass
from decimal import Decimal
import json
import logging

from . import config
from . import data
from . import db
from . import models
from . import utils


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
                # and other.account_id != posting.account_id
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
    proposed, unmatched = pairings(tx)
    if unmatched:
        plugins = [load_plugin(name, tx) for name in cfg.balance.plugins]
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
        if not proposed:
            print("Nothing to do")
            return

        proposed.sort(key=lambda pr: min(p.date for p in pr.postings))

        def display(postings):
            for p in postings:
                account = tx.query(models.Account).lookup(id=p.account_id)
                symbol = "+" if p.id is None else "<" if p.amount < 0 else ">"
                print(
                    "%s %s %-20s %-20s %-35s %s %8.02f"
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

        storage = data.Storage(cfg.data)
        for proposal in proposed:
            p1 = proposal.postings[0]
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
                    posting = balancing_posting(p1, account)
                    link_postings(storage, tx, [p1, posting])
                    tx.commit()
                else:
                    print("Skipped")
            elif proposal.kind == "pairing":
                if (
                    utils.input_with_prefill("PAIR the matching postings? ", "yes")
                    == "yes"
                ):
                    link_postings(storage, tx, proposal.postings)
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


def balancing_posting(posting: models.Posting, account: models.Account):
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id,
        date=posting.date,
        payee=posting.payee,
        description=posting.description,
        amount=-posting.amount,
        currency=posting.currency,
        cost_amount=None,
        cost_currency=None,
        transaction_id=None,
        source_id=None,
    )


def link_postings(
    storage: data.Storage, tx: db.Transaction, postings: list[models.Posting]
):
    # create db transaction
    transaction = tx.insert(models.Transaction(id=None))

    # create/update records in db
    for posting in postings:
        posting = posting._replace(transaction_id=transaction.id)
        account = tx.query(models.Account).lookup(id=posting.account_id)
        if posting.id is None:
            storage.write(
                tx,
                posting,
                account,
                set(),
            )
        else:
            storage.update(tx, posting, account)
