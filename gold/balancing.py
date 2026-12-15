import logging

from . import data, db, models, utils
from .plugins import BasePlugin

logger = logging.getLogger("balance")


def pending_transactions(tx: db.Transaction) -> list[list[models.Posting]]:
    """Unbalanced transactions, then lone postings without a transaction, oldest first."""
    pending = []
    for p in list(
        tx.query(models.Posting)
        .filter(db.ne("transaction_id", None))
        .group_by("transaction_id")
        .having("CAST(SUM(cost_amount) AS INT) != 0")
        .order_by("timestamp")
    ):
        pending.append(list(tx.query(models.Posting).filter_by(transaction_id=p.transaction_id)))

    pending += [[p] for p in tx.query(models.Posting).filter_by(transaction_id=None).order_by("timestamp")]
    return pending


def auto_balance(
    tx: db.Transaction,
    journal: data.Journal,
    plugins: list[BasePlugin],
    exclude: set[int] = frozenset(),
) -> int:
    """Balance pending postings that a plugin is certain about, except posting ids in exclude.

    Returns the number of transactions balanced.
    """
    balanced = 0
    for postings in pending_transactions(tx):
        if any(p.id in exclude for p in postings):
            continue
        for plugin in plugins:
            prediction = plugin.auto(tx, postings)
            if prediction:
                logger.info("%s auto-balanced %s", plugin.name, describe(tx, postings, prediction))
                apply_postings_changes(
                    tx, journal, postings, postings + prediction, source={"auto": plugin.name}, action="Auto"
                )
                balanced += 1
                break
    return balanced


def describe(tx: db.Transaction, postings: list[models.Posting], prediction: list[models.Posting]) -> str:
    """One line summary, e.g. 2026-12-01 'Interest on cash' £1.23: Assets:Bank -> Income:Interest"""

    def accounts(ps: list[models.Posting]) -> str:
        return ", ".join(tx.query(models.Account).one(id=p.account_id).name for p in ps)

    first = postings[0]
    total = utils.sum_cost_amount(postings)
    return (
        f"{utils.format_timestamp(first.timestamp)} {first.description!r} "
        f"{utils.format_amount(total, first.cost_currency)}: {accounts(postings)} -> {accounts(prediction)}"
    )


def apply_postings_changes(
    tx: db.Transaction,
    journal: data.Journal,
    old: list[models.Posting],
    new: list[models.Posting],
    source: dict | None = None,
    action: str | None = None,
):
    entries = []
    new_ids = {p.id for p in new}
    transaction_ids = {p.transaction_id for p in new}

    if len(transaction_ids) > 1:
        # Not a single transaction
        # - creating new postings onto an existing transaction (not pairing)
        # - merging two transctions
        for p in new:
            if p.transaction_id:
                entries.append(data.UpdateTransactionEntry(p.key, "yes"))

    for posting in new:
        if posting.id is None:
            # create
            account = tx.query(models.Account).one(id=posting.account_id)
            posting = posting._replace(key=data.unique_key())
            entries.append(data.AddPostingEntry(posting, account.name, "yes"))
        else:
            old_posting = next(p for p in old if p.id == posting.id)
            if old_posting != posting:
                updates = {posting._fields[i]: posting[i] for i in range(len(posting)) if old_posting[i] != posting[i]}
                if "account_id" in updates:
                    account_id = updates.pop("account_id")
                    account = tx.query(models.Account).one(id=account_id)
                    updates["account"] = account.name
                entries.append(data.UpdatePostingEntry(posting.key, updates))

            if posting.transaction_id is None:
                # adding existing onto a transaction
                entries.append(data.UpdateTransactionEntry(posting.key, "yes"))

    # removals from transaction
    for posting in old:
        if posting.id is not None and posting.id not in new_ids:
            entries.append(data.DeletePostingEntry(posting.key))

    if not entries:
        return False

    if action is None:
        if any(transaction_ids):
            action = "Edit"
        else:
            action = "Pair" if all(new_ids) else "Balancing" if any(new_ids) else "New"
    description = (
        action
        + " "
        + ", ".join(f"{p.description!r} {p.currency} {p.amount}" for p in new[:3])
        + ("…" if len(new) > 3 else "")
    )
    journal.log(
        tx,
        entries,
        description=description,
        source=source or {"manual": "balancing"},
    )
    return True
