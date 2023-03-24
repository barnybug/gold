from rich.text import Text
from textual.coordinate import Coordinate
from textual.widgets import (
    DataTable,
)
from textual.reactive import reactive

from .. import db
from .. import models
from .. import utils


class PostingsTable(DataTable):
    postings = reactive(list[models.Posting])
    abbr_accounts = reactive(False)

    def __init__(self, conn: db.Connection, extra_columns={}, **kwargs) -> None:
        self.conn = conn
        self.extra_columns = extra_columns
        super().__init__(**kwargs)

    def on_mount(self):
        self.zebra_stripes = True
        self.cursor_type = "row"
        self.add_columns(
            "Date",
            "[i]Payee[/] Description",
            "Account",
            "Amount",
            *list(self.extra_columns.keys()),
        )

    def watch_postings(self, postings: list[models.Posting]):
        with self.conn.begin() as tx:

            def account_name(posting):
                if posting.account_id is None:
                    return ""
                account = tx.query(models.Account).one(id=posting.account_id)
                if self.abbr_accounts:
                    return account.abbr
                return account.name

            def format_amount(p):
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

            rows = [
                [
                    # Use Text explicitly to avoid parsing as markdown
                    Text(posting.timestamp.strftime("%Y-%m-%d")),
                    Text.from_markup(
                        f"[i]{posting.payee or ''}[/] {posting.description or ''}".strip(),
                        emoji=False,
                    ),
                    Text(account_name(posting)),
                    format_amount(posting),
                ]
                + [fn(posting) for fn in self.extra_columns.values()]
                for posting in postings
            ]
        row = self.cursor_row
        if row >= len(rows):
            row = max(len(rows) - 1, 0)
        self.clear()
        self.add_rows(rows)
        self.cursor_coordinate = Coordinate(row, 0)
