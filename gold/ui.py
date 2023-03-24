from dataclasses import dataclass
from decimal import Decimal
import string

from rich.text import Text
from textual.app import App, ComposeResult
from textual import events
from textual.coordinate import Coordinate
from textual.widgets import (
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    Input,
    Static,
    Tabs,
    Tree,
)
from textual.reactive import reactive
from textual.containers import Vertical

from . import config
from . import db
from . import models
from . import utils


@dataclass
class Account:
    name: str
    children: dict[str, "Account"]
    id: int | None = None
    total: Decimal = Decimal()

    @property
    def is_leaf(self):
        return not (self.children)

    def walk(self):
        yield self
        for child in self.children.values():
            yield from child.walk()

    @property
    def descendant_ids(self) -> list[int]:
        return [node.id for node in self.walk() if node.id is not None]

    @property
    def descendant_total(self) -> Decimal:
        return sum((node.total for node in self.walk()), Decimal())


def build_account_tree(tx: db.Transaction):
    # sum totals
    tx.execute(
        "SELECT account_id, SUM(amount) AS total FROM postings WHERE currency='GBP' GROUP BY account_id"
    )
    totals = {account_id: Decimal(total) / 100 for account_id, total in tx}

    accounts = tx.query(models.Account).filter(db.eq("closed", None)).order_by("name")
    root = Account("", {}, None)
    for account in accounts:
        n = account.name
        sep = [i + 1 for i, ch in enumerate(n) if ch == ":"]
        node = root

        for a, b in zip([0] + sep, sep + [len(n) + 1]):
            p = n[a : b - 1]
            if p not in node.children:
                node.children[p] = Account(n[: b - 1], {})
            node = node.children[p]

        node.id = account.id
        node.total = totals.get(account.id, Decimal())

    return root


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


class AccountsTree(Static):
    def compose(self) -> ComposeResult:
        tree = Tree("root", id="tree")
        tree.show_root = False
        tree.guide_depth = 3

        cfg = config.load()
        conn = db.connect(cfg.data)
        with conn.begin() as tx:
            root_account = build_account_tree(tx)

        def traverse(account: Account, tree_node):
            if account.is_leaf:
                tree_node.allow_expand = False
                return

            for name, child_account in account.children.items():
                total = utils.format_amount(child_account.descendant_total, "GBP")
                child_node = tree_node.add(f"{name:20s} {total}", child_account)
                traverse(child_account, child_node)

        traverse(root_account, tree.root)
        tree.root.expand()
        for node in tree.root.children:
            node.expand()

        yield tree

    def on_key(self, event: events.Key) -> None:
        if event.character and event.character in string.ascii_letters:
            c = event.character.upper()
            tree = self.query_one(Tree)
            line = tree.cursor_line
            for line in range(tree.cursor_line + 1, tree.last_line + 1):
                node = tree.get_node_at_line(line)
                if str(node.label).startswith(c):
                    tree.select_node(node)
                    break

            event.stop()

    def clear(self):
        self.query_one(Tree).select_node(None)


class Journal(Static):
    account_selected: Account | None = None

    BINDINGS = [
        ("c", "clear_filters", "Clear filters"),
        ("/", "search", "Search"),
    ]

    def __init__(self, conn: db.Connection, **kwargs) -> None:
        self.conn = conn
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        tree = AccountsTree(id="tree")
        tree.focus()
        yield tree
        with Vertical():
            yield Input(id="search", placeholder="Search")
            # AutoComplete(
            #     Input(id="account", placeholder="Account"),
            #     Dropdown(items=items),
            #     id="autocomplete",
            # ),
            postings = PostingsTable(self.conn, id="postings")
            postings.focus()
            postings.abbr_accounts = True
            yield postings

            yield PostingsTable(self.conn, id="details")

    def on_mount(self):
        self.load_data()

    def on_tree_node_selected(self, event: Tree.NodeSelected):
        self.account_selected = event.node.data
        self.load_data()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "search":
            self.load_data()

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            # Progressively close bits
            table = self.query_one("#details", PostingsTable)
            input = self.query_one("#search", Input)
            if table.display:
                table.display = False
            elif input.display:
                input.display = False
                input.value = ""
                if input.has_focus:
                    self.query_one("#postings", PostingsTable).focus()

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "account":
            self.load_data()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        if event.data_table.id == "postings":
            self.display_row(event.cursor_row)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        if event.data_table.id == "postings":
            table = self.query_one("#details", PostingsTable)
            if table.display:
                self.display_row(event.cursor_row)

    def display_row(self, cursor_row: int):
        postings = self.query_one("#postings", PostingsTable)
        posting = postings.postings[cursor_row]

        table = self.query_one("#details", PostingsTable)
        table.display = True
        with self.conn.begin() as tx:
            postings = list(
                tx.query(models.Posting)
                .filter_by(transaction_id=posting.transaction_id)
                .order_by("amount")
            )
            table.postings = postings

    def load_data(self):
        input_search = self.query_one("#search", Input)
        text_filter = input_search.value if input_search.display else None
        with self.conn.begin() as tx:
            q = tx.query(models.Posting).order_by("timestamp DESC").limit(400)
            if self.account_selected is not None:
                account_ids = self.account_selected.descendant_ids
                q = q.filter(db.in_("account_id", account_ids))

            if text_filter:
                filter = db.or_(
                    db.like("payee", f"%{text_filter}%"),
                    db.like("description", f"%{text_filter}%"),
                )
                q = q.filter(filter)

            table = self.query_one("#postings", PostingsTable)
            table.postings = list(q)

    def action_search(self) -> None:
        input_search = self.query_one("#search", Input)
        input_search.display = True
        input_search.focus()

    def action_clear_filters(self) -> None:
        tree = self.query_one(AccountsTree)
        tree.clear()
        self.account_selected = None
        input_search = self.query_one("Input#search")
        input_search.value = ""
        self.load_data()


class GoldApp(App):
    """A Textual app to manage stopwatches."""

    BINDINGS = [
        ("d", "toggle_dark", "Toggle dark mode"),
        ("q", "quit", "Quit"),
    ]
    CSS_PATH = "gold.css"
    TITLE = "Gold"

    def __init__(self, **kwargs):
        cfg = config.load()
        self.conn = db.connect(cfg.data)
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Journal(self.conn, id="journal")
        yield Footer()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated):
        self.query_one(ContentSwitcher).current = event.tab.id

    def action_toggle_dark(self) -> None:
        self.dark = not self.dark

    def action_quit(self) -> None:
        self.exit()
