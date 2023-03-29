from rich.text import Text
from textual.coordinate import Coordinate
from textual.widgets import (
    DataTable,
)
from textual.reactive import reactive

from .. import db
from .. import models
from .. import utils
from ..utils import Position


class PostingsTable(DataTable):
    postings = reactive(list[models.Posting])
    abbr_accounts = reactive(False)

    def __init__(self, conn: db.Connection, **kwargs) -> None:
        self.conn = conn
        super().__init__(**kwargs)
        self.cursor_type = "row"
        self.add_column("Date", width=12)
        # TODO: size this to remainder of window dynamically
        self.add_column("[i]Payee[/] Description", width=80)
        self.add_column("Account")
        self.add_column("Amount")
        self.zebra_stripes = True

    def watch_postings(self, postings: list[models.Posting]):
        # remember row position
        row = self.cursor_row
        if row >= len(postings):
            row = max(len(postings) - 1, 0)

        with self.conn.begin() as tx:
            rows = (
                self.posting_row(tx, posting, i) for i, posting in enumerate(postings)
            )
            self.clear()
            self.add_rows(rows)

        # restore row position
        self.cursor_coordinate = Coordinate(row, 0)

    def select_posting(self, posting: models.Posting):
        row = self.postings.index(posting)
        self.cursor_coordinate = Coordinate(row, 0)

    def format_amount(self, p):
        if (p.amount, p.currency) != (p.cost_amount, p.cost_currency):
            return Text.assemble(
                utils.format_amount(p.amount, p.currency),
                " ",
                (
                    utils.format_amount(p.cost_amount, p.cost_currency),
                    "grey53",
                ),
                justify="right",
            )

        return Text(
            utils.format_amount(p.amount, p.currency),
            justify="right",
        )

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int):
        def account_name(posting):
            if posting.account_id is None:
                return ""
            account = tx.query(models.Account).one(id=posting.account_id)
            if self.abbr_accounts:
                return account.abbr
            return account.name

        return [
            # Use Text explicitly to avoid parsing as markdown
            Text(posting.timestamp.strftime("%Y-%m-%d")),
            Text.from_markup(
                f"[i]{posting.payee or ''}[/] {posting.description or ''}".strip(),
                emoji=False,
            ),
            Text(account_name(posting)),
            self.format_amount(posting),
        ]


class BalancingTable(PostingsTable):
    def on_mount(self):
        super().on_mount()
        self.add_column("From")

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int):
        row = super().posting_row(tx, posting, i)
        row.append(Text("Suggested" if posting.id is None else "Existing"))
        return row


class JournalTable(PostingsTable):
    balance = reactive(Position)

    def on_mount(self):
        self.add_column("Balance")
        super().on_mount()

    def watch_postings(self, postings: list[models.Posting]):
        # Work backwards from latest balance
        self.balances = []
        balance = self.balance
        for p in postings:
            self.balances.append(balance)
            balance = balance - Position({p.currency: p.amount})
        super().watch_postings(postings)

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int):
        row = super().posting_row(tx, posting, i)
        row.append(
            utils.format_amount(self.balances[i][posting.currency], posting.currency)
        )
        return row
