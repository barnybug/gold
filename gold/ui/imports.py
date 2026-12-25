import logging
from datetime import UTC, datetime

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

from .. import config, credentials, data, db, importers, models, utils
from ..utils import format_timestamp


class ImportsTable(DataTable):
    imports = reactive(list)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cursor_type = "row"
        self.zebra_stripes = True
        self.last_status = {}

    def watch_imports(self, imports: list):
        self.clear(True)
        self.add_column("Account")
        self.add_column("Type")
        self.add_column("Last Refresh")
        self.add_column("Status", key="Status", width=40)

        def _timestamp(d: datetime | None) -> str:
            if d is None:
                return ""
            return d.replace(tzinfo=UTC).astimezone(None).strftime("%Y-%m-%d %H:%M")

        for i in imports:
            account = ", ".join(i.accounts) or "unknown"
            if len(account) > 70:
                account = account[:70] + "..."
            self.add_row(
                Text(account),
                Text(i.icfg.module),
                Text(_timestamp(i.last_refresh)),
                Text(self.last_status.get(i.id, "")),
                key=i.id,
            )

    def update_status(self, importer: importers.Importer, msg: str) -> None:
        self.last_status[importer.id] = msg
        self.update_cell(
            row_key=importer.id,
            column_key="Status",
            value=msg,
        )


class ImporterLogHandler(logging.Handler):
    def __init__(self, importer):
        super().__init__()
        self.importer = importer
        self.table = None
        self.msg = None

    def on_mount(self, table):
        self.table = table
        if self.msg:
            self.table.update_status(self.importer, self.msg)

    def emit(self, record):
        self.msg = self.format(record)
        if self.table:
            self.table.update_status(self.importer, self.msg)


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

        # table isn't mounted until first viewed, but we want to capture logging prior to this.
        def create_handler(importer):
            handler = ImporterLogHandler(importer)
            handler.setLevel(logging.INFO)
            importer.logger.addHandler(handler)
            return handler

        self.handlers = [create_handler(importer) for importer in self.manager.importers]

    def compose(self) -> ComposeResult:
        yield Header()
        yield ImportsTable()
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one(ImportsTable)
        table.imports = self.manager.importers
        for h in self.handlers:
            h.on_mount(table)

    async def action_run_import(self):
        table = self.query_one(ImportsTable)
        imp = table.imports[table.cursor_row]
        # This command must run in a worker so the UI remains responsive.
        self.run_worker(self.import_run(imp), name="single_import", exit_on_error=False)

    async def import_run(self, imp):
        credentials.unlocker.reset()
        try:
            await imp.run(self.conn, force=True)
        except Exception as ex:
            imp.logger.exception("Importer failed: %s", ex)
