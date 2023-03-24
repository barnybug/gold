from dataclasses import dataclass
from decimal import Decimal
import string

from textual.app import App, ComposeResult
from textual import events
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
from textual.containers import Vertical

from .balance import BalanceScreen, TransactionScreen, PostingEditor
from .postings import PostingsTable
from .. import config
from .. import db
from .. import models
from .. import utils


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


def copy_postings(postings: list[models.Posting]):
    return [
        models.Posting(
            id=None,
            key=None,
            account_id=other.account_id,
            timestamp=other.timestamp,
            payee=other.payee,
            description=other.description,
            amount=other.amount,
            currency=other.currency,
            cost_amount=other.cost_amount,
            cost_currency=other.cost_currency,
        )
        for other in postings
    ]


class Journal(Static):
    account_selected: Account | None = None

    BINDINGS = [
        ("b", "push_screen('balance')", "Balance screen"),
        ("c", "copy_transaction", "Copy transaction"),
        ("/", "search", "Search"),
        ("escape", "escape", "Clear filters"),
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
            self.display_row()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        if event.data_table.id == "postings":
            table = self.query_one("#details", PostingsTable)
            if table.display:
                self.display_row()

    def current_transaction(self):
        table = self.query_one("#postings", PostingsTable)
        posting = table.postings[table.cursor_row]
        with self.conn.begin() as tx:
            postings = list(
                tx.query(models.Posting)
                .filter_by(transaction_id=posting.transaction_id)
                .order_by("amount")
            )
            return postings

    def display_row(self):
        table = self.query_one("#details", PostingsTable)
        table.postings = self.current_transaction()
        table.display = True

    def load_data(self):
        input_search = self.query_one("#search", Input)
        text_filter = input_search.value if input_search.display else None
        with self.conn.begin() as tx:
            q = (
                tx.query(models.Posting)
                .order_by("timestamp DESC, transaction_id DESC")
                .limit(400)
            )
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

    def action_copy_transaction(self) -> None:
        screen = TransactionScreen()
        screen.postings = copy_postings(self.current_transaction())
        self.app.push_screen(screen)

    def action_escape(self) -> None:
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


class GoldApp(App):
    """A Textual app to manage stopwatches."""

    BINDINGS = [
        ("d", "toggle_dark", "Toggle dark mode"),
        ("q", "quit", "Quit"),
    ]
    CSS_PATH = "gold.css"
    SCREENS = {
        "balance": BalanceScreen(),
    }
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
