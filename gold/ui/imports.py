from datetime import datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Container
from textual.message import Message
from textual.reactive import reactive
from textual.screen import ModalScreen, Screen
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

from .. import config, data, db, importers, models, utils
from ..utils import format_timestamp


class ImportsTable(DataTable):
    imports = reactive(list)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True

    def watch_imports(self, imports: list):
        self.clear(True)
        self.add_column("Account")
        self.add_column("Type")
        self.add_column("Last Refresh")
        for i in imports:
            self.add_row(
                Text(i.account),
                Text(i.icfg.module),
                Text(format_timestamp(i.last_refresh)),
            )


class ImportsScreen(Screen):
    BINDINGS = [
        ("r", "run_import", "Run import"),
        ("i", "app.pop_screen", "Hide imports"),
        ("escape", "app.pop_screen", "Close"),
    ]
    TITLE = "Gold - Imports"

    def __init__(self, manager: importers.Manager, conn: db.Connection):
        super().__init__()
        self.manager = manager
        self.conn = conn

    def compose(self) -> ComposeResult:
        yield Header()
        table = ImportsTable()
        yield table
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(ImportsTable).imports = self.manager.importers

    async def action_run_import(self):
        table = self.query_one(ImportsTable)
        imp = table.imports[table.cursor_row]
        # This command must run in a worker so the UI remains responsive.
        self.run_worker(self.import_run(imp), name="single_import", exit_on_error=False)

    async def import_run(self, imp):
        await imp.run(self.conn, force=True)
