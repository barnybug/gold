from dataclasses import dataclass
from decimal import Decimal

from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import (
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Markdown,
    Static,
    Tab,
    Tabs,
    Tree,
)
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
        tree.root.expand_all()

        yield tree

    def clear(self):
        self.query_one(Tree).select_node(None)


class Journal(Static):
    account_selected: Account | None = None

    BINDINGS = [
        ("c", "clear_filters", "Clear filters"),
        ("s", "toggle_search", "Toggle search"),
    ]

    def compose(self) -> ComposeResult:
        tree = AccountsTree(id="tree")
        tree.focus()
        yield tree
        with Vertical():
            yield Input(id="search", placeholder="Search", classes="hide")
            # AutoComplete(
            #     Input(id="account", placeholder="Account"),
            #     Dropdown(items=items),
            #     id="autocomplete",
            # ),
            table = DataTable(id="postings")
            table.zebra_stripes = True
            table.cursor_type = "row"
            yield table
            yield Markdown("""# Transaction""", id="details")

    def on_mount(self):
        table = self.query_one(DataTable)
        table.add_columns("Date", "Payee/Description", "Account", "Amount")
        self.load_data()

    def on_tree_node_selected(self, event: Tree.NodeSelected):
        self.account_selected = event.node.data
        self.load_data()

    def on_input_changed(self):
        table = self.query_one(DataTable)
        table.clear()
        self.load_data()

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "account":
            self.load_data()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        self.query_one("#details").add_class("show")

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        self.query_one("#details").remove_class("show")

    def load_data(self):
        input_search = self.query_one("Input#search")
        if "show" in input_search.classes:
            text_filter = input_search.value
        else:
            text_filter = None
        cfg = config.load()
        conn = db.connect(cfg.data)
        with conn.begin() as tx:
            q = tx.query(models.Posting).order_by("timestamp DESC").limit(400)
            if self.account_selected is not None:
                account_ids = self.account_selected.descendant_ids
                q = q.filter(db.in_("account_id", account_ids))
            # account = tx.query(models.Account).first(name=account_filter)
            # if account:
            #     q = q.filter(db.eq("account_id", account.id))
            if text_filter:
                filter = db.or_(
                    db.like("payee", f"%{text_filter}%"),
                    db.like("description", f"%{text_filter}%"),
                )
                q = q.filter(filter)

            rows = [
                [
                    # Use Text explicitly to avoid parsing as markdown
                    Text(posting.timestamp.strftime("%Y-%m-%d")),
                    Text(f"{posting.payee or ''} {posting.description or ''}".strip()),
                    Text(tx.query(models.Account).one(id=posting.account_id).name),
                    Text(
                        utils.format_amount(posting.amount, posting.currency),
                        justify="right",
                    ),
                ]
                for posting in list(q)
            ]
        table = self.query_one(DataTable)
        table.clear()
        table.add_rows(rows)

    def action_toggle_search(self) -> None:
        input_search = self.query_one("Input#search")
        input_search.toggle_class("hide", "show")
        if "show" in input_search.classes:
            input_search.focus()
        self.load_data()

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

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Tabs(
            Tab("Journal", id="journal"),
            Tab("Balance Sheet", id="balance"),
        )
        with ContentSwitcher():
            yield Journal(id="journal")
            yield Label("TODO", id="balance")
        yield Footer()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated):
        self.query_one(ContentSwitcher).current = event.tab.id

    def action_toggle_dark(self) -> None:
        self.dark = not self.dark

    def action_quit(self) -> None:
        self.exit()
