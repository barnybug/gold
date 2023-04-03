from datetime import datetime

from textual.app import ComposeResult
from textual.containers import Container
from textual.message import Message
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
)
from textual.screen import ModalScreen, Screen

from .. import config
from .. import data
from .. import db
from .. import utils


class AccountsScreen(Screen):
    BINDINGS = [
        ("a", "add", "Add account"),
        ("r", "rename", "Rename account"),
        ("escape", "app.pop_screen", "Close"),
    ]
    TITLE = "Gold - Accounts"

    def __init__(self, cfg: config.Config, conn: db.Connection):
        super().__init__()
        self.cfg = cfg
        self.conn = conn
        self.journal = data.Journal.open(self.cfg)

    def compose(self) -> ComposeResult:
        yield Header()
        yield Button("Add account", id="add")
        yield Button("Rename account", id="rename")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "add":
            self.action_add()
        elif event.button.id == "rename":
            self.action_rename()

    def action_add(self):
        self.app.push_screen(AddScreen())

    def on_add_screen_submitted(self, event: "AddScreen.Submitted"):
        entries = [data.UpdateAccountEntry(event.name, {"opened": event.opened})]
        with self.conn.begin() as tx:
            self.journal.log(
                tx,
                entries,
                description=f"Add account {event.name}",
                source={"user": "ui"},
            )

    def action_rename(self):
        self.app.push_screen(RenameScreen())

    def on_rename_screen_submitted(self, event: "RenameScreen.Submitted"):
        entries = [data.UpdateAccountEntry(event.old, {"name": event.new})]
        with self.conn.begin() as tx:
            self.journal.log(
                tx,
                entries,
                description=f"Rename account {event.old}->{event.new}",
                source={"user": "ui"},
            )


class AddScreen(ModalScreen):
    class Submitted(Message):
        def __init__(self, name: str, opened: datetime) -> None:
            super().__init__()
            self.name = name
            self.opened = opened

    def compose(self) -> ComposeResult:
        yield Label("Add Account", id="title")
        yield Input(placeholder="Name", id="name")
        yield Input(placeholder="Open date", id="opened")
        with Container(id="buttons"):
            yield Button("Add", id="add")
            yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "add":
            # TODO validation
            name = self.query_one("#name", Input)
            opened = self.query_one("#opened", Input)
            self.app.pop_screen()
            opened = utils.parse_timestamp(opened.value)
            event = AddScreen.Submitted(name.value, opened)
            self.app.screen.post_message(event)
        elif event.button.id == "cancel":
            self.app.pop_screen()


class RenameScreen(ModalScreen):
    class Submitted(Message):
        def __init__(self, old: str, new: str) -> None:
            super().__init__()
            self.old = old
            self.new = new

    def compose(self) -> ComposeResult:
        yield Label("Rename Account", id="title")
        yield Input(placeholder="Old name", id="old")
        yield Input(placeholder="New name", id="new")
        with Container(id="buttons"):
            yield Button("Rename", id="rename")
            yield Button("Cancel", id="cancel")

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "rename":
            # TODO validation
            old = self.query_one("#old", Input)
            new = self.query_one("#new", Input)
            self.app.pop_screen()
            event = RenameScreen.Submitted(old.value, new.value)
            self.app.screen.post_message(event)
        elif event.button.id == "cancel":
            self.app.pop_screen()
