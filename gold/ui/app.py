import asyncio
import itertools
import logging
import re
import string
from dataclasses import dataclass, field
from decimal import Decimal

from textual import events, on
from textual.app import App, ComposeResult
from textual.containers import Vertical
from textual.logging import TextualHandler
from textual.message import Message
from textual.reactive import reactive
from textual.screen import Screen
from textual.theme import Theme
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    Input,
    Tree,
)
from textual.widgets._tree import TreeNode
from textual.widgets.tree import TreeNode

from .. import config, data, db, importers, models, utils
from ..utils import Position
from . import dialog, logs
from .accounts import AccountsScreen
from .balance import BalanceScreen, TransactionScreen, empty_posting
from .postings import JournalTable, PostingsTable


@dataclass
class Account:
    name: str
    children: dict[str, "Account"]
    id: int | None = None
    total: Position = field(default_factory=Position)

    def walk(self):
        yield self
        for child in self.children.values():
            yield from child.walk()

    @property
    def descendant_ids(self) -> list[int]:
        return [node.id for node in self.walk() if node.id is not None]

    @property
    def descendant_total(self) -> Position:
        return sum((node.total for node in self.walk()), Position())


def build_account_tree(tx: db.Transaction, closed: bool):
    # sum totals
    tx.execute("SELECT account_id, currency, SUM(amount) AS total FROM postings GROUP BY account_id, currency")
    positions = {
        account_id: Position({currency: Decimal(total) / 100 for _, currency, total in group})
        for account_id, group in itertools.groupby(tx, lambda row: row[0])
    }

    accounts = tx.query(models.Account).order_by("name")
    if not closed:
        accounts = accounts.filter(db.eq("closed", None))
    root = Account("", {}, None)
    for account in accounts:
        n = account.name
        sep = [i + 1 for i, ch in enumerate(n) if ch == ":"]
        node = root

        for a, b in zip([0] + sep, sep + [len(n) + 1], strict=False):
            p = n[a : b - 1]
            if p not in node.children:
                node.children[p] = Account(n[: b - 1], {})
            node = node.children[p]

        node.id = account.id
        node.total = positions.get(account.id, Position())

    return root


class AccountsTree(Tree):
    root_account: reactive[Account | None] = reactive(None)

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs, label="root")

    def on_mount(self):
        self.show_root = False
        self.guide_depth = 3
        return super().on_mount()

    class NodeUnselected(Message):
        pass

    class RebuildTree(Exception):
        pass

    def watch_root_account(self, root_account: Account):
        if root_account is None:
            return

        def traverse(account: Account, tree_node: TreeNode):
            a, b = len(account.children), len(tree_node.children)
            if a > b:  # add nodes
                for _ in range(a - b):
                    tree_node.add("", expand=account is root_account)
                    # expand first level initially
            elif a < b:  # remove nodes
                # Tree doesn't support remove
                raise AccountsTree.RebuildTree()

            assert len(account.children) == len(tree_node.children)
            for name, child_node in itertools.zip_longest(account.children, tree_node.children):
                child_account = account.children[name]
                values = [
                    utils.format_amount(value, currency)
                    for currency, value in child_account.descendant_total.items()
                    if currency in utils.CURRENCIES
                ]
                total = ", ".join(values)
                # gbp = child_account.descendant_total.get("GBP", Decimal())
                # total = utils.format_amount(gbp, "GBP")
                child_node.label = f"{name:20s} {total}"
                child_node.data = child_account
                if child_node.is_expanded:
                    child_node.expand()
                child_node.allow_expand = bool(child_account.children)

                traverse(child_account, child_node)

        try:
            traverse(root_account, self.root)
        except AccountsTree.RebuildTree:
            self.clear()
            traverse(root_account, self.root)

    def _get_node(self, line: int) -> TreeNode | None:
        if line == -1:
            return None
        return super()._get_node(line)

    @property
    def account_selected(self) -> Account | None:
        if node := self.cursor_node:
            return node.data
        return None

    def validate_cursor_line(self, value: int) -> int:
        if value == -1:
            return value
        return super().validate_cursor_line(value)

    def on_key(self, event: events.Key) -> None:
        if event.character and event.character in string.ascii_uppercase:
            c = event.character.upper()
            line = self.cursor_line
            for line in range(self.cursor_line + 1, self.last_line + 1):
                node = self.get_node_at_line(line)
                if str(node.label).startswith(c):
                    self.select_node(node)
                    break

            event.stop()

        elif event.key == "escape":
            self.cursor_line = -1
            self.post_message(self.NodeUnselected())
            event.stop()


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


class SearchInput(Input):
    def action_scroll_down(self):
        # Focus the postings table
        self.app.screen.focus_next()


class MainScreen(Screen):
    BINDINGS = [
        ("a", "add_transaction", "Add transaction"),
        ("b", "app.push_screen('balance')", "Balance screen"),
        ("c", "copy_transaction", "Copy transaction"),
        ("d", "delete_transaction", "Delete transaction"),
        ("e", "edit_transaction", "Edit transaction"),
        ("m", "app.push_screen('accounts')", "Accounts screen"),
        ("/", "search", "Search"),
        ("x", "toggle_closed", "Toggle closed accounts"),
        ("escape", "escape", "Clear filters"),
    ]
    AUTO_FOCUS = "#postings"

    show_closed = reactive(False)

    def __init__(self, cfg: config.Config, conn: db.Connection, **kwargs) -> None:
        super().__init__(**kwargs)
        self.cfg = cfg
        self.conn = conn
        self._changes_refresh = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield AccountsTree(id="tree")
        with Vertical():
            yield SearchInput(id="search", placeholder="Search")
            postings = JournalTable(self.conn, id="postings")
            postings.abbr_accounts = True
            postings.thread_marker = True
            yield postings

            table = PostingsTable(self.conn, id="details")
            table.abbr_accounts = True
            yield table
        yield Footer()

    def on_mount(self):
        self.load_account_tree()
        self.load_data()

    @on(Tree.NodeSelected)
    def on_account_selected(self):
        self.load_data()

    @on(AccountsTree.NodeUnselected)
    def on_account_unselected(self):
        self.load_data()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == "search":
            self.load_data()

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        if event.data_table.id == "postings":
            self.display_row()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted):
        if event.data_table.id == "postings":
            table = self.query_one("#details", PostingsTable)
            if table.display:
                self.display_row()

    def _on_screen_resume(self) -> None:
        # check for data changes
        if self.conn.total_changes > self._changes_refresh:
            self.load_account_tree()
            self.load_data()
            self._changes_refresh = self.conn.total_changes
        return super()._on_screen_resume()

    def current_transaction(self):
        table = self.query_one("#postings", JournalTable)
        if table.cursor_row >= len(table.postings):
            return None
        posting = table.postings[table.cursor_row]
        if posting.transaction_id is None:
            return [posting], posting
        with self.conn.begin() as tx:
            postings = list(
                tx.query(models.Posting).filter_by(transaction_id=posting.transaction_id).order_by("amount")
            )
            posting = next((p for p in postings if p.id == posting.id), None)
            return postings, posting

    def display_row(self):
        details = self.query_one("#details", PostingsTable)
        details.postings, posting = self.current_transaction()
        details.select_posting(posting)
        details.display = True

    def load_account_tree(self):
        with self.conn.begin() as tx:
            self.root_account = build_account_tree(tx, self.show_closed)
            tree = self.query_one(AccountsTree)
            tree.root_account = self.root_account

    def load_data(self):
        input_search = self.query_one("#search", Input)
        text_filter = input_search.value if input_search.display else None
        with self.conn.begin() as tx:
            q = (
                tx.query(models.Posting)
                .order_by("DATE(timestamp) DESC, transaction_id DESC, timestamp DESC")
                # Ensure transactions on the same date are grouped together
                .limit(2000)
            )
            tree = self.query_one(AccountsTree)
            if account := tree.account_selected:
                account_ids = account.descendant_ids
                balance = account.descendant_total
                q = q.filter(db.in_("account_id", account_ids))
            else:
                balance = self.root_account.descendant_total
                account_ids = []

            if text_filter:
                filters = [
                    db.like("payee", f"%{text_filter}%"),
                    db.like("description", f"%{text_filter}%"),
                ]
                if re.fullmatch(r"[A-Z0-9]{3,}", text_filter):
                    filters.append(db.like("currency", f"{text_filter}%"))
                try:
                    number = Decimal(text_filter)
                    filters.append(db.eq("ABS(amount)", number))
                    filters.append(db.eq("ABS(cost_amount)", number))
                except ArithmeticError:
                    pass
                q = q.filter(db.or_(*filters))

            postings = list(q)

            if text_filter:
                # Set balance to total, as this is just a subset of entries on the account
                balance = sum(Position({p.currency: p.amount}) for p in postings)

            if len(account_ids) == 1 and postings and not text_filter:
                assertions = (
                    tx.query(models.Assertion)
                    .filter_by(account_id=account_ids[0])
                    .filter(db.gt("timestamp", postings[-1].timestamp))
                    .order_by("timestamp DESC")
                )
                assertions = list(assertions)
            else:
                assertions = []

            table = self.query_one("#postings", JournalTable)
            table.balance = balance
            table.assertions = assertions
            table.postings = postings

    def action_search(self) -> None:
        input_search = self.query_one("#search", Input)
        input_search.display = True
        input_search.focus()

    def action_add_transaction(self) -> None:
        screen = TransactionScreen(self.cfg, self.conn)
        table = self.query_one("#postings", JournalTable)
        if table.cursor_row < len(table.postings):
            account_id = table.postings[table.cursor_row].account_id
        else:
            account_id = None
        screen.postings = [empty_posting(account_id)]
        self.app.push_screen(screen)

    def action_copy_transaction(self) -> None:
        if ret := self.current_transaction():
            screen = TransactionScreen(self.cfg, self.conn)
            screen.postings = copy_postings(ret[0])
            self.app.push_screen(screen)

    def action_delete_transaction(self) -> None:
        self.app.push_screen(
            dialog.Dialog(
                "Are you sure you want to delete this transaction?",
                id="delete_transaction",
            )
        )

    def action_toggle_closed(self) -> None:
        self.show_closed = not self.show_closed
        self.load_account_tree()

    def on_dialog_confirm(self, event: dialog.Dialog.Confirm):
        if event.dialog.id == "delete_transaction":
            if ret := self.current_transaction():
                postings, _ = ret
                entries = [data.DeletePostingEntry(posting.key) for posting in postings]
                description = (
                    "Delete "
                    + ", ".join(f"{p.description!r} {p.currency} {p.amount}" for p in postings[:3])
                    + ("…" if len(postings) > 3 else "")
                )
                journal = data.Journal.open(self.cfg)
                with self.conn.begin() as tx:
                    journal.log(
                        tx,
                        entries,
                        description=description,
                        source={"manual": "deletion"},
                    )
                self.load_account_tree()
                self.load_data()

    def action_edit_transaction(self) -> None:
        if ret := self.current_transaction():
            screen = TransactionScreen(self.cfg, self.conn)
            screen.postings = ret[0]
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
                self.query_one("#postings", JournalTable).focus()


logs_screen = logs.LogsScreen()


def configure_logging():
    textual_handler = TextualHandler()
    logging.basicConfig(
        datefmt="[%X]",
        format="[blue]%(name)s[/] %(message)s",
        level=logging.DEBUG,
        handlers=[textual_handler, logs_screen],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


gold_theme = Theme(
    name="gold",
    primary="#D2691E",
    secondary="#B8860B",
    foreground="#D8DEE9",
    dark=True,
    variables={
        "input-selection-background": "#D2691E 35%",
    },
)


class GoldApp(App):
    """A Textual app to manage stopwatches."""

    BINDINGS = [
        ("l", "app.push_screen('logs')", "Show logs"),
        ("r", "imports", "Run imports"),
        ("q", "quit", "Quit"),
    ]
    CSS_PATH = "gold.css"
    TITLE = "Gold"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cfg = config.load()
        self.conn = db.connect(self.cfg.data)
        self.install_screen(BalanceScreen(self.cfg, self.conn), "balance")
        self.install_screen(AccountsScreen(self.cfg, self.conn), "accounts")
        self.install_screen(logs_screen, "logs")

    def on_mount(self):
        self.register_theme(gold_theme)
        self.theme = "gold"

    def compose(self) -> ComposeResult:
        self.push_screen(MainScreen(self.cfg, self.conn))
        self.run_worker(self.action_imports(force=False), name="imports", exit_on_error=False)
        return super().compose()

    async def action_imports(self, force=True):
        self.sub_title = "Checking imports…"
        stats = utils.ImportStats()
        failures = 0
        completed = 0
        awaitables = await importers.check_all(self.conn, self.cfg, force=force)
        async for done in asyncio.as_completed(awaitables):
            completed += 1
            try:
                result = await done
                if result is not None:
                    stats += result
                self.sub_title = f"Checking imports… ({completed}/{len(awaitables)}) {stats}"
            except Exception:
                failures += 1

        self.sub_title = f"{stats} {f'({failures} failures)' if failures else ''}"

    async def action_quit(self) -> None:
        if isinstance(self.screen, MainScreen):
            # Exit straight away from main screen
            self.exit()
        else:
            # Prompt to confirm if quitting from one of the other screens
            await self.push_screen(dialog.Dialog("Are you sure you want to quit?", id="quit"))

    def on_dialog_confirm(self, event: dialog.Dialog.Confirm):
        if event.dialog.id == "quit":
            self.exit()


configure_logging()
