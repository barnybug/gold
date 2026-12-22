from rich.text import Text
from textual.coordinate import Coordinate
from textual.reactive import reactive
from textual.widgets import (
    DataTable,
)

from .. import db, models, utils
from ..utils import Position


def thread_marker(previous, posting, pnext):
    if posting.transaction_id is None:
        return "★ "
    if previous and previous.transaction_id == posting.transaction_id:
        if pnext and pnext.transaction_id == posting.transaction_id:
            return "├─"
        return "└─"
    if pnext and pnext.transaction_id == posting.transaction_id:
        return "┌─"
    return "  "


class PostingsTable(DataTable):
    postings = reactive(list[models.Posting])
    abbr_accounts = reactive(False)
    thread_marker = reactive(False)

    def __init__(self, conn: db.Connection, **kwargs) -> None:
        self.conn = conn
        super().__init__(**kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True

    def setup_columns(self):
        self.add_column("Date", width=12)
        # TODO: size this to remainder of window dynamically
        # width = max(self.size.width, 10)
        width = 75
        self.add_column("[i]Payee[/] Description", width=width)
        self.add_column("Account")
        self.add_column("Amount")

    def watch_postings(self, postings: list[models.Posting]):
        self.setup_rows()

    def setup_rows(self):
        # remember row position
        row = self.cursor_row
        if row >= len(self.postings):
            row = max(len(self.postings) - 1, 0)

        with self.conn.begin() as tx:
            self.accounts = {account.id: account for account in tx.query(models.Account)}
            rows = (self.posting_row(tx, posting, i) for i, posting in enumerate(self.postings))
            self.clear(True)
            self.setup_columns()
            self.add_rows(rows)

        # restore row position
        self.cursor_coordinate = Coordinate(row, 0)

        # set height
        self.styles.height = max(len(self.postings) + 3, 7)  # + 2x border, header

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

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int) -> list:
        def account_name(posting):
            if posting.account_id is None:
                return ""
            account = self.accounts[posting.account_id]
            if self.abbr_accounts:
                return account.abbr
            return account.name

        parts = []
        previous = self.postings[i - 1] if i > 0 else None
        pnext = self.postings[i + 1] if i < len(self.postings) - 1 else None
        if self.thread_marker:
            parts.append(thread_marker(previous, posting, pnext))
        styles = ("grey53", "grey37") if posting.pending else ("bold", "normal")
        if posting.payee:
            parts.append((posting.payee, styles[0]))
            parts.append(" ")
        if posting.description:
            parts.append((posting.description, styles[1]))
        return [
            # Use Text explicitly to avoid parsing as markdown
            Text(posting.timestamp.strftime("%Y-%m-%d")),
            Text.assemble(*parts),
            Text(account_name(posting)),
            self.format_amount(posting),
        ]


class BalancingTable(PostingsTable):
    def setup_columns(self):
        super().setup_columns()
        self.add_column("From")

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int):
        row = super().posting_row(tx, posting, i)
        row.append(Text("Suggested" if posting.id is None else "Existing"))
        return row


class JournalTable(PostingsTable):
    balance = reactive(Position)
    assertions = reactive(list[models.Assertion])

    def setup_columns(self):
        super().setup_columns()
        self.add_column("Balance")

    def watch_postings(self, postings: list[models.Posting]):
        # Work backwards from latest balance
        self.balances = []
        balance = self.balance
        for p in postings:
            self.balances.append(balance)
            balance = balance - Position({p.currency: p.amount})
        self.asserted: list[models.Assertion | None] = [None] * len(postings)
        for assertion in self.assertions:
            # find the first posting this assertion follows timewise
            i = next(
                (
                    i
                    for i, p in enumerate(self.postings)
                    if p.timestamp < assertion.timestamp and p.currency == assertion.currency
                ),
                None,
            )
            if i is None:
                continue
            self.asserted[i] = assertion

        super().watch_postings(postings)

    def balance_cell(self, posting: models.Posting, i: int):
        balance = self.balances[i]
        balance_currency = balance.get(posting.currency, 0)
        s = utils.format_amount(balance_currency, posting.currency)
        a = self.asserted[i]
        if a is None:
            return s
        diff = a.amount - balance_currency
        if diff.is_zero():
            return Text(s, "green")

        expected = utils.format_amount(a.amount, a.currency)
        diff_formatted = utils.format_amount(diff, a.currency)
        if diff > 0:
            s = f"{s} [{expected} under {diff_formatted}]"
        else:
            s = f"{s} [{expected} over {diff_formatted}]"
        return Text(s, "red")

    def posting_row(self, tx: db.Transaction, posting: models.Posting, i: int):
        row = super().posting_row(tx, posting, i)
        row.append(self.balance_cell(posting, i))
        return row
