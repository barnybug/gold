from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from rich.text import Text
from textual.app import App, ComposeResult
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
        yield Static("Edit Posting", id="title")
        with self.conn.begin() as tx:
            self.account = (
                tx.query(models.Account).one(id=self.posting.account_id)
                if self.posting.account_id
                else None
            )
            accounts = list(
                tx.query(models.Account).filter_by(closed=None).order_by("name")
            )

        input = Input(self.account.name if self.account else "", id="account")
        input.focus()
        items = [DropdownItem(account.name) for account in accounts]
        yield AutoComplete(input, Dropdown(items=items))
        yield Input(self.posting.timestamp.strftime(FORMAT), id="date")
        yield Input(self.posting.payee, id="payee")
        yield Input(self.posting.description, id="description")
        yield Input(str(self.posting.amount), id="amount")
        yield Input(self.posting.currency, id="currency")

    def on_input_changed(self, event: Input.Changed):
        with self.conn.begin() as tx:
            self.account = tx.query(models.Account).first(name=event.value)

    def on_input_submitted(self, event: Input.Submitted):
        self.action_submitted()

    def action_submitted(self):
        amount = Decimal(self.query_one("#amount", Input).value)
        currency = self.query_one("#currency", Input).value
        posting = models.Posting(
            id=None,
            timestamp=datetime.strptime(self.query_one("#date", Input).value, FORMAT),
            key=None,
            account_id=self.account.id if self.account else None,
            payee=self.query_one("#payee", Input).value,
            description=self.query_one("#description", Input).value,
            amount=amount,
            currency=currency,
            cost_amount=amount,
            cost_currency=currency,
        )
        self.post_message(self.Submitted(posting))


class PostingsTable(DataTable):
    postings = reactive(list[models.Posting])

    def __init__(self, conn: db.Connection, **kwargs) -> None:
        self.conn = conn
        super().__init__(**kwargs)

    def on_mount(self):
        self.add_columns("Date", "Payee/Description", "Account", "Amount", "From")
        return super().on_mount()

    def watch_postings(self, postings: list[models.Posting]):
        self.clear()
        with self.conn.begin() as tx:
            rows = [
                [
                    # Use Text explicitly to avoid parsing as markdown
                    Text(posting.timestamp.strftime("%Y-%m-%d %H:%M:%S")),
                    Text(f"{posting.payee or ''} {posting.description or ''}".strip()),
                    Text(
                        tx.query(models.Account).one(id=posting.account_id).name
                        if posting.account_id
                        else ""
                    ),
                    Text(
                        utils.format_amount(posting.amount, posting.currency),
                        justify="right",
                    ),
                    Text("Suggested" if posting.id is None else "Existing"),
                ]
                for posting in postings
            ]
        self.add_rows(rows)


# class ReadonlyPosting(Posting):
#     def __init__(self, posting: models.Posting, account: models.Account, **kwargs):
#         self.posting = posting
#         self.account = account
#         super().__init__(**kwargs)

#     def compose(self) -> ComposeResult:
#         yield Label(self.account.name, id="account")
#         yield Label(self.posting.timestamp.strftime("%Y-%m-%d %H:%M:%S"), id="date")
#         yield Label(self.posting.payee, id="payee")
#         yield Label(self.posting.description, id="description")
#         yield Label(str(self.posting.amount), id="amount")
#         yield Label(self.posting.currency, id="currency")


FORMAT = "%Y-%m-%d %H:%M:%S"


class BalanceApp(App):
    BINDINGS = [
        ("a", "add_row", "Add row"),
        ("d", "delete_row", "Delete row"),
        ("o", "ok", "OK"),
        ("s", "skip", "Skip"),
        ("q", "quit", "Quit"),
    ]
    CSS_PATH = "gold.css"

    def __init__(self):
        super().__init__()
        self.skipped = set()
        self.cfg = config.load()
        self.conn = db.connect(self.cfg.data)
        self.journal = data.Journal.open(self.cfg)

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Label("text", id="pending")
        table = PostingsTable(self.conn, id="postings")
        table.zebra_stripes = True
        table.cursor_type = "row"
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
        table = self.query_one(PostingsTable)
        if self.proposals:  # get next
            self.proposal = self.proposals.pop(0)
        elif self.suggest_proposals():
            self.proposal = self.proposals.pop(0)
        else:  # done
            label = self.query_one("#pending", Label)
            label.update("Done")
            table.visible = False
            buttons = self.query_one("#buttons", Container)
            buttons.visible = False
            return

        with self.conn.begin() as tx:
            self.update_postings(self.proposal.postings)

    def update_postings(self, postings: list[models.Posting]):
        table = self.query_one(PostingsTable)
        table.postings = postings
        label = self.query_one("#remainder", Label)
        total = sum((p.amount for p in postings), Decimal())
        label.update("Remainder: " + utils.format_amount(total, "GBP"))

        ok = self.query_one("#ok", Button)
        label.set_class(total.is_zero(), "zero")
        ok.disabled = not total.is_zero()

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

            # Last option completely manual transaction (ie no account guessed)
            # proposals.append(
            #     Proposal("create", [posting, balancing_posting(posting, None)])
            # )
        self.proposals = proposals
        return True

    def action_add_row(self):
        table = self.query_one(PostingsTable)
        posting = balancing_posting(table.postings, None)
        self.update_postings(table.postings + [posting])

    def action_delete_row(self):
        table = self.query_one(PostingsTable)
        postings = table.postings[:]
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

            action = "Pair" if all(p.id for p in table.postings) else "Balancing"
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

            self.next_proposal()

    def action_skip(self):
        self.proposals = []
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
    # TODO: balancing multiple currency
    total = sum((p.amount for p in postings), Decimal())
    return models.Posting(
        id=None,
        key=None,
        account_id=account.id if account else None,
        timestamp=postings[0].timestamp,
        payee=postings[0].payee,
        description=postings[0].description,
        amount=-total,
        currency=postings[0].currency,
        cost_amount=-total,
        cost_currency=postings[0].cost_currency,
        transaction_id=None,
        source_id=None,
    )
