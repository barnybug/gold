import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from textual.app import ComposeResult
from textual.containers import Container
from textual.coordinate import Coordinate
from textual.message import Message
from textual.reactive import var
from textual.screen import Screen
from textual.validation import Length, Number
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Select,
)

from .. import config, data, db, models, plugins, utils
from .postings import BalancingTable


@dataclass
class Proposal:
    postings: list[models.Posting]


class PostingEditor(Screen):
    BINDINGS = [
        ("escape", "app.pop_screen", "Pop screen"),
        ("down", "app.focus_next", ""),
        ("up", "app.focus_previous", ""),
    ]

    class Submitted(Message):
        def __init__(self, posting: models.Posting) -> None:
            self.posting = posting
            super().__init__()

    def __init__(self, conn: db.Connection, posting: models.Posting, **kwargs) -> None:
        self.conn = conn
        self.posting = posting
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        with Container(id="grid"):
            yield Label("Edit Posting", id="title")
            with self.conn.begin() as tx:
                self.account = (
                    tx.query(models.Account).one(id=self.posting.account_id) if self.posting.account_id else None
                )
                # only show open accounts
                q = tx.query(models.Account).filter(db.eq("closed", None)).order_by("name")
                accounts = list(q)
                account_ids = {a.id for a in accounts}
                if self.account and self.account.id not in account_ids:
                    # add in closed current account
                    accounts.append(self.account)

            yield Label("Date")
            yield Input(
                utils.format_timestamp(self.posting.timestamp),
                id="date",
                classes="two",
                validators=utils.TimestampValidator(False),
            )
            yield Label("Account")
            yield Select[int](
                [(account.name, account.id) for account in accounts],
                id="account",
                classes="two",
                prompt="Select an account",
                value=self.account.id if self.account else Select.BLANK,
            )
            yield Label("Payee")
            yield Input(self.posting.payee, id="payee", classes="two")
            yield Label("Description")
            yield Input(self.posting.description, id="description", classes="two")
            yield Label("Amount")
            yield Input(str(self.posting.amount), id="amount", validators=Number())
            yield Input(
                self.posting.currency,
                id="currency",
                classes="currency",
                validators=utils.CurrencyValidator(),
            )
            yield Label("Cost")
            yield Input(str(self.posting.cost_amount), id="cost_amount", validators=Number())
            yield Input(
                self.posting.cost_currency,
                id="cost_currency",
                classes="currency",
                validators=utils.CurrencyValidator(),
            )

    def on_input_changed(self, event: Input.Changed):
        if event.input.id in ("amount", "cost_amount", "currency", "cost_currency"):
            a = self.query_one("#amount", Input)
            c = self.query_one("#currency", Input)
            ca = self.query_one("#cost_amount", Input)
            cc = self.query_one("#cost_currency", Input)
            if event.input.id == "amount" and c.value == cc.value:
                with ca.prevent():
                    ca.value = event.value
            elif event.input.id == "cost_amount" and c.value == cc.value:
                with a.prevent():
                    a.value = event.value

    def on_input_submitted(self, event: Input.Submitted):
        invalid = bool(self.query(".-invalid"))
        if not invalid:
            self.action_submitted()

    def _posting(self):
        amount = Decimal(self.query_one("#amount", Input).value)
        currency = self.query_one("#currency", Input).value
        cost_amount = Decimal(self.query_one("#cost_amount", Input).value)
        cost_currency = self.query_one("#cost_currency", Input).value
        timestamp = utils.parse_timestamp(self.query_one("#date", Input).value)
        account_select: Select[int] = self.query_one("#account", Select)
        account = account_select.value
        posting = models.Posting(
            id=self.posting.id,
            timestamp=timestamp,
            key=self.posting.key,
            account_id=account if isinstance(account, int) else None,
            payee=self.query_one("#payee", Input).value,
            description=self.query_one("#description", Input).value,
            amount=amount,
            currency=currency,
            cost_amount=cost_amount,
            cost_currency=cost_currency,
            transaction_id=self.posting.transaction_id,
            pending=self.posting.pending,
        )
        return posting

    def action_submitted(self):
        self.app.pop_screen()
        # Post submitted to calling screen
        posting = self._posting()
        self.app.screen.post_message(self.Submitted(posting))


class TransactionScreen(Screen):
    BINDINGS = [
        ("a", "add_row", "Add row"),
        ("d, delete, backspace", "delete_row", "Delete row"),
        ("o", "ok", "OK"),
        ("b", "balance", "Balance"),
        ("shift+enter", "edit_only", "Edit only"),
        ("escape", "app.pop_screen", "Close"),
    ]
    TITLE = "Gold - Balance"

    # Contains original (unmodified) postings
    postings = var(list[models.Posting])

    def __init__(self, cfg: config.Config, conn: db.Connection):
        super().__init__()
        self.cfg = cfg
        self.conn = conn
        self.journal = data.Journal.open(self.cfg)
        self.edit_only = False

    def compose(self) -> ComposeResult:
        yield Header()
        table = BalancingTable(self.conn, id="postings")
        table.focus(True)
        yield table
        yield Label("", id="remainder")
        with Container(id="buttons"):
            yield from self.buttons()
        yield Footer()

    def buttons(self):
        yield Button("[u]O[/u]K", id="ok", variant="success")

    def validate(self, postings: list[models.Posting]) -> bool:
        label = self.query_one("#remainder", Label)
        if not postings:
            label.update("")
            return False

        if len(set(p.cost_currency for p in postings)) > 1:
            label.update("Costs must be in a single currency")
            label.remove_class("valid")
            return False

        total = utils.sum_cost_amount(postings)
        currency = postings[0].cost_currency if postings else "GBP"
        label.update("Remainder: " + utils.format_amount(total, currency))
        label.set_class(total.is_zero(), "valid")

        if any(p.account_id is None for p in postings):
            return False

        return True

    def on_mount(self):
        if self.postings:
            # Initially populated with postings
            self.watch_postings(self.postings)

    def watch_postings(self, postings: list[models.Posting]):
        if not self.is_attached:
            return
        table = self.query_one(BalancingTable)
        table.postings = postings
        valid = self.validate(postings)
        ok = self.query_one("#ok", Button)
        ok.disabled = not valid

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "ok":
            self.action_ok()
        elif event.button.id == "add":
            self.action_add_row()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        table = self.query_one(BalancingTable)
        posting = table.postings[event.cursor_row]
        editor = PostingEditor(self.conn, posting)
        self.app.push_screen(editor)
        self.edit_only = False

    def action_edit_only(self):
        table = self.query_one(BalancingTable)
        posting = table.postings[table.cursor_row]
        editor = PostingEditor(self.conn, posting)
        self.app.push_screen(editor)
        self.edit_only = True

    def action_balance(self):
        table = self.query_one(BalancingTable)
        posting = table.postings[table.cursor_row]
        postings = table.postings[:]
        total = sum(p.amount for i, p in enumerate(table.postings) if i != table.cursor_row)
        postings[table.cursor_row] = posting._replace(cost_amount=-total, amount=-total)
        self.watch_postings(postings)

    def on_posting_editor_submitted(self, event: PostingEditor.Submitted):
        table = self.query_one(BalancingTable)
        original = table.postings[table.cursor_row]
        postings = []
        for i, p in enumerate(table.postings):
            if i == table.cursor_row:
                # the row having been edited
                postings.append(event.posting)
            elif not self.edit_only:
                # update matching details in other entries
                if original.timestamp == p.timestamp:
                    p = p._replace(timestamp=event.posting.timestamp)
                if original.payee == p.payee:
                    p = p._replace(payee=event.posting.payee)
                if original.description == p.description:
                    p = p._replace(description=event.posting.description)
                if len(table.postings) == 2:  # pair of balancing postings
                    p = p._replace(cost_amount=-event.posting.cost_amount)
                    if p.currency == event.posting.currency:
                        # Only balance amounts if same currency
                        p = p._replace(amount=-event.posting.amount)
                postings.append(p)
            else:
                postings.append(p)
        self.watch_postings(postings)

    def action_add_row(self):
        table = self.query_one(BalancingTable)
        if table.postings:
            posting = balancing_posting(table.postings, None)
        else:
            posting = empty_posting()
        new_postings = table.postings + [posting]
        self.watch_postings(new_postings)
        table.cursor_coordinate = Coordinate(len(new_postings) - 1, 0)  # select new row

    def action_delete_row(self):
        table = self.query_one(BalancingTable)
        postings = table.postings[:]
        if postings:
            postings.pop(table.cursor_row)
            self.watch_postings(postings)

    def action_ok(self):
        ok = self.query_one("#ok", Button)
        if ok.disabled:  # unbalanced
            return
        table = self.query_one(BalancingTable)
        with self.conn.begin() as tx:
            apply_postings_changes(tx, self.journal, self.postings, table.postings)
        self.transaction_done()

    def transaction_done(self):
        self.postings = []
        self.app.pop_screen()


def apply_postings_changes(
    tx: db.Transaction,
    journal: data.Journal,
    old: list[models.Posting],
    new: list[models.Posting],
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
        source={"manual": "balancing"},
    )
    return True


class BalanceScreen(TransactionScreen):
    BINDINGS = [
        ("s", "skip", "Skip"),
    ]

    def __init__(
        self,
        cfg: config.Config,
        conn: db.Connection,
        plugins: list[plugins.BasePlugin],
    ):
        self.logger = logging.getLogger("balance")
        self.skipped = set()
        self.finished = False
        self.plugins = plugins
        super().__init__(cfg, conn)

    def buttons(self):
        yield Button("[u]O[/u]K", id="ok", variant="success")
        yield Button("[u]S[/u]kip", id="skip", variant="warning")

    def on_mount(self):
        self.proposals = []
        self.next_proposal()

    def suggest_proposals(self):
        with self.conn.begin() as tx:
            pending: list[list[models.Posting]] = []
            # unbalanced transactions
            for p in list(
                tx.query(models.Posting)
                .filter(db.ne("transaction_id", None))
                .group_by("transaction_id")
                .having("CAST(SUM(cost_amount) AS INT) != 0")
                .order_by("timestamp")
            ):
                transaction = list(tx.query(models.Posting).filter_by(transaction_id=p.transaction_id))
                if any(p.id in self.skipped for p in transaction):
                    continue
                pending.append(transaction)

            # lone postings without transactions
            pending += [
                [p]
                for p in tx.query(models.Posting).filter_by(transaction_id=None).order_by("timestamp")
                if p.id not in self.skipped
            ]

            self.app.sub_title = f"{len(pending)} pending"

            if not pending:
                self.proposals = []
                return False

            proposals = []
            unique_keys = set()
            postings = pending[0]
            self.skipped.update(p.id for p in postings)

            # Suggestions
            for plugin in self.plugins:
                name = plugin.__module__
                for prediction in plugin.predict(tx, postings, pending[1:]):
                    # key by value and accounts only (not date/description)
                    key = tuple(sorted((p.account_id, p.amount) for p in prediction))
                    if key in unique_keys:
                        self.logger.info("%s skipped duplicate prediction: %s", name, prediction)
                        continue
                    unique_keys.add(key)
                    self.logger.info("%s prediction: %s", name, prediction)
                    proposals.append(Proposal(postings + prediction))

            if not proposals:
                # suggest empty if no others
                self.logger.info("empty suggestion")
                proposals.append(Proposal(postings))

        self.proposals = proposals
        return True

    def next_proposal(self):
        if self.proposals:  # get next
            self.proposal = self.proposals.pop(0)
        elif self.suggest_proposals():
            self.proposal = self.proposals.pop(0)
        else:  # done - close screen
            self.finished = True
            super().transaction_done()
            # reset
            self.skipped = set()
            if self.suggest_proposals():
                self.proposal = self.proposals.pop(0)
            else:
                return

        self.postings = self.proposal.postings

    def transaction_done(self):
        self.proposals = []  # clear all other suggestions
        self.next_proposal()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "skip":
            self.action_skip()

    def action_skip(self):
        self.next_proposal()


def balancing_posting(postings: list[models.Posting], account: models.Account | None):
    total = utils.sum_cost_amount(postings)
    payee = None if len(postings) > 1 else postings[0].payee
    description = None if len(postings) > 1 else postings[0].description
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id if account else None,
        timestamp=postings[0].timestamp,
        payee=payee,
        description=description,
        amount=-total,
        currency=postings[0].cost_currency,
        cost_amount=-total,
        cost_currency=postings[0].cost_currency,
        transaction_id=None,
        source_id=None,
    )


def empty_posting(account_id=None):
    now = datetime.utcnow()
    return models.Posting(
        id=None,
        key=None,
        account_id=account_id,
        timestamp=now,
        payee=None,
        description=None,
        amount=Decimal(),
        currency="GBP",
        cost_amount=Decimal(),
        cost_currency="GBP",
        transaction_id=None,
        source_id=None,
    )
