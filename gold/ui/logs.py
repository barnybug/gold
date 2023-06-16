import logging

from rich.text import Text
from textual.app import ComposeResult
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widgets import (
    Footer,
    Header,
    TextLog,
)


class LogsScreen(Screen, logging.Handler):
    BINDINGS = [
        ("l", "app.pop_screen", "Hide logs"),
        ("escape", "app.pop_screen", "Close"),
    ]

    def __init__(self):
        super().__init__()
        logging.Handler.__init__(self)
        self.formatter = logging.Formatter("%(message)s")
        self.messages = []

    def compose(self) -> ComposeResult:
        yield Header()
        yield TextLog(markup=True)
        yield Footer()

    def on_mount(self):
        text_log = self.query_one(TextLog)
        for text in self.messages:
            text_log.write(text)

    LEVEL_COLOUR = {
        logging.INFO: "blue",
        logging.ERROR: "red",
        logging.DEBUG: "grey53",
        logging.WARNING: "yellow",
        logging.CRITICAL: "bright_red",
    }

    def emit(self, record: logging.LogRecord) -> None:
        """Invoked by logging."""

        text = Text.assemble(
            (record.levelname, self.LEVEL_COLOUR[record.levelno]),
            " ",
            (record.name, "sea_green3"),
            " ",
            self.format(record),
        )
        try:
            text_log = self.query_one(TextLog)
            text_log.write(text)
        except NoMatches:
            # preserve for later
            self.messages.append(text)
