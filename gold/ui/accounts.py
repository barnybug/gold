from datetime import datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Container
from textual.message import Message
from textual.validation import Length
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
)
from textual.reactive import reactive
from textual.screen import ModalScreen, Screen

from .. import config
from .. import data
from .. import db
from .. import models
from .. import utils
from ..utils import format_timestamp


class AccountsTable(DataTable):
    accounts = reactive(list[models.Account])

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True

    def watch_accounts(self, accounts: list[models.Account]):
        self.clear(True)
        self.add_column("Name")
        self.add_column("Opened")
        self.add_column("Closed")
        for account in accounts:
            self.add_row(
                Text(account.name),
                format_timestamp(account.opened),
                format_timestamp(account.closed),
            )


class AccountsScreen(Screen):
    BINDINGS = [
        ("a", "add", "Add account"),
        ("e", "edit", "Edit account"),
        ("escape", "app.pop_screen", "Close"),
    ]
    TITLE = "Gold - Accounts"

    show_closed = reactive(False)

    def __init__(self, cfg: config.Config, conn: db.Connection):
        super().__init__()
        self.cfg = cfg
        self.conn = conn
        self.journal = data.Journal.open(self.cfg)

    def compose(self) -> ComposeResult:
        yield Header()
        table = AccountsTable()
        yield table
        yield Checkbox("Show closed accounts", id="show_closed")
        with Container(id="buttons"):
            yield Button("Add account", variant="success", id="add")
            yield Button("Edit account", variant="primary", id="edit")
        yield Footer()

    def watch_show_closed(self, value: bool):
        self.update_accounts()

    def on_checkbox_changed(self, event: Checkbox.Changed):
        self.show_closed = event.value

    @property
    def current_account(self) -> models.Account:
        table = self.query_one(AccountsTable)
        return table.accounts[table.cursor_row]

    def update_accounts(self):
        table = self.query_one(AccountsTable)
        with self.conn.begin() as tx:
            q = tx.query(models.Account).order_by("name")
            if not self.show_closed:
                q = q.filter(db.eq("closed", None))
            table.accounts = list(q)

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "add":
            self.action_add()
        elif event.button.id == "edit":
            self.action_edit()

    def action_add(self):
        self.app.push_screen(
            EditAccountScreen("Add Account", account_name=self.current_account.name)
        )

    def action_edit(self):
        self.app.push_screen(EditAccountScreen("Edit Account", self.current_account))

    def on_edit_account_screen_submitted(self, event: "EditAccountScreen.Submitted"):
        if event.account is None:
            description = f"Add account '{event.name}'"
            entry = data.UpdateAccountEntry(
                event.name, {"opened": event.opened, "closed": event.closed}
            )
        else:
            updates = {}
            description = None
            if event.account.name != event.name:
                description = f"Rename account '{event.account.name}'->'{event.name}'"
                updates["name"] = event.name
            if event.account.opened != event.opened:
                updates["opened"] = event.opened
            if event.account.closed != event.closed:
                if event.account.closed is None:
                    description = f"Close account '{event.account.name}'"
                updates["closed"] = event.closed
            if not updates:
                return
            if len(updates) > 1 or not description:
                description = f"Edit account '{event.name}'"
            entry = data.UpdateAccountEntry(event.account.name, updates)

        with self.conn.begin() as tx:
            self.journal.log(
                tx,
                [entry],
                description=description,
                source={"user": "ui"},
            )
        self.update_accounts()


class EditAccountScreen(ModalScreen):
    BINDINGS = [
        ("escape", "app.pop_screen", "Close"),
    ]

    def __init__(
        self,
        title: str,
        account: models.Account | None = None,
        account_name: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.title = title
        self.account = account
        self.account_name = account_name

    class Submitted(Message):
        def __init__(
            self,
            account: models.Account | None,
            name: str,
            opened: datetime | None,
            closed: datetime | None,
        ) -> None:
            super().__init__()
            self.account = account
            self.name = name
            self.opened = opened
            self.closed = closed

    def compose(self) -> ComposeResult:
        if self.account:
            name = self.account.name
            # Times changing DST->BST
            opened = str(self.account.opened) if self.account.opened else ""
            closed = str(self.account.closed) if self.account.closed else ""
        else:
            name = self.account_name
            opened = ""
            closed = ""

        with Container():
            yield Label(self.title, id="title")
            with Container(id="grid"):
                yield Label("Name")
                yield Input(
                    name,
                    placeholder="Name",
                    id="name",
                    validators=[Length(1)]
                )
                yield Label("Open date")
                yield Input(
                    opened,
                    placeholder="Open date",
                    id="opened",
                    validators=[
                        utils.timestamp_validator(True),
                    ],
                )
                yield Label("Close date")
                yield Input(
                    closed,
                    placeholder="Close date",
                    id="closed",
                    validators=[
                        utils.timestamp_validator(True),
                    ],
                )
            with Container(id="buttons"):
                yield Button(self.title.split()[0], variant="success", id="ok", disabled=True)
                yield Button("Cancel", id="cancel")

    def on_input_changed(self, event: Input.Changed):
        self.query_one("#ok").disabled = bool(self.query(".-invalid"))

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "ok":
            name = self.query_one("#name", Input)
            opened = self.query_one("#opened", Input)
            closed = self.query_one("#closed", Input)
            # Times changing DST->BST
            opened = utils.parse_timestamp(opened.value) if opened.value else None
            closed = utils.parse_timestamp(closed.value) if closed.value else None
            self.app.pop_screen()
            event = EditAccountScreen.Submitted(
                self.account, name.value, opened, closed
            )
            self.app.screen.post_message(event)
        elif event.button.id == "cancel":
            self.app.pop_screen()
