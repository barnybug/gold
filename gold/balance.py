import base64
from dataclasses import dataclass
from decimal import Decimal
import json
import logging
from typing import Optional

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
        tx.query(models.Posting).filter_by(transaction_id=None).order_by("timestamp")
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


def pairings(posting: models.Posting, others: list[models.Posting]):
    for other in others:
        if (
            Decimal(other.amount) == Decimal(posting.amount).copy_negate()
            and other.currency == posting.currency
        ):
            yield other


def suggest_proposals(cfg: config.Config, tx: db.Transaction):
    seen = set()
    while True:
        pending = list(
            tx.query(models.Posting)
            .filter_by(transaction_id=None)
            .order_by("timestamp")
        )
        pending = [p for p in pending if p.id not in seen]
        if not pending:
            return
        proposals = []
        posting = pending[0]
        seen.add(posting.id)

        # Pairings
        for other in pairings(posting, pending[1:]):
            proposals.append(Proposal("pairing", [posting, other]))

        # ML suggestions
        plugins = [load_plugin(name, tx) for name in cfg.balance.plugins]
        account = tx.query(models.Account).one(id=posting.account_id)
        for plugin in plugins:
            for prediction in plugin.predict(tx, posting, account):
                proposals.append(Proposal("create", [posting] + prediction))

        # Last option completely manual transaction (ie no account guessed)
        proposals.append(
            Proposal("create", [posting, balancing_posting(posting, None)])
        )

        yield proposals


def balance():
    cfg = config.load()
    conn = db.connect(cfg.data)
    with conn.begin() as tx:

        def display(postings):
            for p in postings:
                account_name = (
                    tx.query(models.Account).one(id=p.account_id).name
                    if p.account_id
                    else "?"
                )
                symbol = "+" if p.id is None else "<" if p.amount < 0 else ">"
                print(
                    "%s %s %-20s %-20s %-35s %s %8.02f"
                    % (
                        symbol,
                        p.timestamp,
                        (p.payee or "")[:20],
                        (p.description or "")[:20],
                        account_name,
                        p.currency,
                        p.amount,
                    )
                )

        journal = data.Journal.open(cfg)
        for proposals in suggest_proposals(cfg, tx):
            # proposed.sort(key=lambda pr: min(p.timestamp for p in pr.postings))
            for proposal in proposals:
                p1 = proposal.postings[0]
                p2 = proposal.postings[1]
                display(proposal.postings)
                if proposal.kind == "create":
                    account = prompt_account(
                        tx, "CREATE balancing posting to account? ", p2.account_id
                    )
                    if account:
                        p2 = p2._replace(account_id=account.id)
                        entries = [
                            data.AddPostingEntry(p2, account.name, "yes"),
                            data.UpdateTransactionEntry(p1.key, "yes"),
                        ]
                        journal.log(
                            tx,
                            entries,
                            description=f"Balancing {p1.description!r} {p1.currency}{p1.amount}",
                            source={"manual": "balancing"},
                        )
                        break
                    else:
                        print("Skipped")
                elif proposal.kind == "pairing":
                    if (
                        utils.input_with_prefill("PAIR the matching postings? ", "yes")
                        == "yes"
                    ):
                        entries = [
                            data.UpdateTransactionEntry(p.key, "yes")
                            for p in proposal.postings
                        ]
                        journal.log(
                            tx,
                            entries,
                            f"Pair {p1.description!r} {p1.currency} {p1.amount}, {p2.description!r} {p2.currency} {p2.amount}",
                            source={"manual": "pairing"},
                        )
                        break
                    else:
                        print("Skipped")
                print()


def prompt_account(tx: db.Transaction, prompt: str, account_id: Optional[int]):
    answer = tx.query(models.Account).one(id=account_id).name if account_id else ""
    while True:
        answer = utils.input_with_prefill(prompt, answer)
        if not answer:
            return None
        account = tx.query(models.Account).first(name=answer)
        if account:
            return account


def balancing_posting(posting: models.Posting, account: Optional[models.Account]):
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id if account else None,
        timestamp=posting.timestamp,
        payee=posting.payee,
        description=posting.description,
        amount=-posting.amount,
        currency=posting.currency,
        cost_amount=-posting.cost_amount,
        cost_currency=posting.cost_currency,
        transaction_id=None,
        source_id=None,
    )
