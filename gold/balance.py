from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from rich.text import Text
from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.screen import Screen
from textual.message import Message
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Static,
)
from textual.containers import Container
from textual.reactive import reactive
from textual_autocomplete import AutoComplete, Dropdown, DropdownItem

from . import config
from . import data
from . import db
from . import models
from . import plugins
from .ui import PostingsTable
from . import utils


@dataclass
class Proposal:
    kind: str
    postings: list[models.Posting]


def pairings(posting: models.Posting, others: list[models.Posting]):
    for other in others:
        if (
            Decimal(other.amount) == Decimal(posting.amount).copy_negate()
            and other.currency == posting.currency
        ):
            yield other


class PostingEditor(Screen):
    BINDINGS = [
        ("escape", "app.pop_screen", "Pop screen"),
        ("enter", "submitted", "Pop screen"),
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
        yield Static("[b]Edit Posting[/]")
        with Container(id="container"):
            with self.conn.begin() as tx:
                self.account = (
                    tx.query(models.Account).one(id=self.posting.account_id)
                    if self.posting.account_id
                    else None
                )
                accounts = list(
                    tx.query(models.Account).filter_by(closed=None).order_by("name")
                )

            yield Label("Date")
            yield Input(self.posting.timestamp.strftime(FORMAT), id="date")
            yield Label("Account")
            input = Input(self.account.name if self.account else "", id="account")
            items = [DropdownItem(account.name) for account in accounts]
            yield AutoComplete(input, Dropdown(items=items))
            yield Label("Payee")
            yield Input(self.posting.payee, id="payee")
            yield Label("Description")
            yield Input(self.posting.description, id="description")
            yield Label("Amount")
            yield Input(str(self.posting.amount), id="amount")
            yield Label("Currency")
            yield Input(self.posting.currency, id="currency")
            yield Label("Cost Amount")
            yield Input(str(self.posting.cost_amount), id="cost_amount")
            yield Label("Cost Currency")
            yield Input(self.posting.cost_currency, id="cost_currency")

    def on_mount(self):
        self.query(Input).first().focus()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "account":
            with self.conn.begin() as tx:
                self.account = tx.query(models.Account).first(name=event.value)
        elif event.input.id in ("amount", "cost_amount", "currency", "cost_currency"):
            a = self.query_one("#amount", Input)
            c = self.query_one("#currency", Input)
            ca = self.query_one("#cost_amount", Input)
            cc = self.query_one("#cost_currency", Input)
            if event.input.id == "amount" and c.value == cc.value:
                ca.value = event.value
            elif event.input.id == "cost_amount" and c.value == cc.value:
                a.value = event.value

    def on_input_submitted(self, event: Input.Submitted):
        self.action_submitted()

    def action_submitted(self):
        amount = Decimal(self.query_one("#amount", Input).value)
        currency = self.query_one("#currency", Input).value
        cost_amount = Decimal(self.query_one("#cost_amount", Input).value)
        cost_currency = self.query_one("#cost_currency", Input).value
        posting = models.Posting(
            id=None,
            timestamp=datetime.strptime(self.query_one("#date", Input).value, FORMAT),
            key=None,
            account_id=self.account.id if self.account else None,
            payee=self.query_one("#payee", Input).value,
            description=self.query_one("#description", Input).value,
            amount=amount,
            currency=currency,
            cost_amount=cost_amount,
            cost_currency=cost_currency,
        )
        self.post_message(self.Submitted(posting))


FORMAT = "%Y-%m-%d %H:%M:%S"


class BalanceApp(App):
    BINDINGS = [
        ("a", "add_row", "Add row"),
        ("backspace", "delete_row", "Delete row"),
        ("o", "ok", "OK"),
        ("s", "skip", "Skip"),
        ("q", "quit", "Quit"),
    ]
    CSS_PATH = "gold.css"
    TITLE = "Gold - Balance"

    def __init__(self):
        super().__init__()
        self.skipped = set()
        self.cfg = config.load()
        self.conn = db.connect(self.cfg.data)
        self.journal = data.Journal.open(self.cfg)

    def source_column(self, posting):
        return Text("Suggested" if posting.id is None else "Existing")

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Label("text", id="pending")
        table = PostingsTable(
            self.conn, extra_columns={"From": self.source_column}, id="postings"
        )
        table.focus(True)
        yield table
        yield Label("", id="remainder")
        with Container(id="buttons"):
            yield Button("[u]O[/u]K", id="ok", variant="success")
            yield Button("[u]S[/u]kip", id="skip", variant="warning")

        yield Footer()

    def on_mount(self):
        self.proposals = []
        self.next_proposal()

    def next_proposal(self):
        if self.proposals:  # get next
            self.proposal = self.proposals.pop(0)
        elif self.suggest_proposals():
            self.proposal = self.proposals.pop(0)
        else:  # done
            label = self.query_one("#pending", Label)
            label.update("Done")
            self.update_postings([])
            return

        self.update_postings(self.proposal.postings)

    def validate(self, postings: list[models.Posting]) -> bool:
        label = self.query_one("#remainder", Label)
        if len(set(p.cost_currency for p in postings)) > 1:
            label.update("Costs must be in a single currency")
            return False
        if len(postings) < 2:
            return False
        if any(p.account_id is None for p in postings):
            return False
        total = sum((p.cost_amount for p in postings), Decimal())
        label.update("Remainder: " + utils.format_amount(total, "GBP"))
        return total.is_zero()

    def update_postings(self, postings: list[models.Posting]):
        table = self.query_one(PostingsTable)
        table.postings = postings
        valid = self.validate(postings)
        label = self.query_one("#remainder", Label)
        label.set_class(valid, "valid")
        ok = self.query_one("#ok", Button)
        ok.disabled = not valid

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "skip":
            self.action_skip()
        elif event.button.id == "ok":
            self.action_ok()
        elif event.button.id == "add":
            self.action_add_row()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        table = self.query_one(PostingsTable)
        posting = table.postings[event.cursor_row]
        if posting.id is None:
            self.push_screen(PostingEditor(self.conn, posting))

    def on_posting_editor_submitted(self, event: PostingEditor.Submitted):
        self.app.pop_screen()
        table = self.query_one(PostingsTable)
        postings = table.postings[:]
        postings[table.cursor_row] = event.posting
        self.update_postings(postings)

    def suggest_proposals(self):
        with self.conn.begin() as tx:
            pending = list(
                tx.query(models.Posting)
                .filter_by(transaction_id=None)
                .order_by("timestamp")
            )
            label = self.query_one("#pending", Label)
            label.update("%s pending postings" % len(pending))
            pending = [p for p in pending if p.id not in self.skipped]
            if not pending:
                self.proposals = []
                return False

            proposals = []
            posting = pending[0]
            self.skipped.add(posting.id)

            # Pairings
            for other in pairings(posting, pending[1:]):
                proposals.append(Proposal("pairing", [posting, other]))

            # ML suggestions
            loaded_plugins = plugins.load_plugins(self.cfg, self.cfg.balance.plugins)
            account = tx.query(models.Account).one(id=posting.account_id)
            for plugin in loaded_plugins:
                for prediction in plugin.predict(tx, posting, account):
                    proposals.append(Proposal("create", [posting] + prediction))

        self.proposals = proposals
        return True

    def action_add_row(self):
        table = self.query_one(PostingsTable)
        if table.postings:
            posting = balancing_posting(table.postings, None)
        else:
            posting = empty_posting()
        new_postings = table.postings + [posting]
        self.update_postings(new_postings)
        table.cursor_coordinate = Coordinate(len(new_postings) - 1, 0)  # select new row

    def action_delete_row(self):
        table = self.query_one(PostingsTable)
        postings = table.postings[:]
        if postings:
            postings.pop(table.cursor_row)
            self.update_postings(postings)

    def action_ok(self):
        ok = self.query_one("#ok", Button)
        if ok.disabled:  # unbalanced
            return
        with self.conn.begin() as tx:
            table = self.query_one(PostingsTable)
            entries = []

            # new postings
            for posting in table.postings:
                if posting.id is None:
                    account = tx.query(models.Account).one(id=posting.account_id)
                    posting = posting._replace(key=data.unique_key())
                    entries.append(data.AddPostingEntry(posting, account.name, "yes"))

            # pairings
            for posting in table.postings:
                if posting.id is not None:
                    p1 = posting
                    entries.append(data.UpdateTransactionEntry(posting.key, "yes"))

            ids = [p.id for p in table.postings]
            action = "Pair" if all(ids) else "Balancing" if any(ids) else "New"
            description = (
                action
                + " "
                + ", ".join(
                    f"{p.description!r} {p.currency} {p.amount}" for p in table.postings
                )
            )
            self.journal.log(
                tx,
                entries,
                description=description,
                source={"manual": "balancing"},
            )
            self.proposals = []  # clear all other suggestions
            self.next_proposal()

    def action_skip(self):
        self.next_proposal()

    def action_quit(self) -> None:
        self.exit()


def prompt_account(tx: db.Transaction, prompt: str, account_id: Optional[int]):
    answer = tx.query(models.Account).one(id=account_id).name if account_id else ""
    while True:
        answer = utils.input_with_prefill(prompt, answer)
        if not answer:
            return None
        account = tx.query(models.Account).first(name=answer)
        if account:
            return account


def balancing_posting(
    postings: list[models.Posting], account: Optional[models.Account]
):
    total = sum((p.cost_amount for p in postings), Decimal())
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id if account else None,
        timestamp=postings[0].timestamp,
        payee=postings[0].payee,
        description=postings[0].description,
        amount=-total,
        currency=postings[0].cost_currency,
        cost_amount=-total,
        cost_currency=postings[0].cost_currency,
        transaction_id=None,
        source_id=None,
    )


def empty_posting():
    now = datetime.utcnow()
    return models.Posting(
        id=None,
        key=None,
        account_id=None,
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
