import logging

from rich.text import Text
from textual.app import ComposeResult
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widgets import (
    Footer,
    Header,
    RichLog,
)


class LogsScreen(Screen, logging.Handler):
    BINDINGS = [
        ("d", "toggle_debug", "Toggle debug"),
        ("l", "app.pop_screen", "Hide logs"),
        ("escape", "app.pop_screen", "Close"),
    ]

    def __init__(self):
        super().__init__()
        logging.Handler.__init__(self)
        self.formatter = logging.Formatter("%(message)s")
        self.display_level = logging.INFO
        self.messages = []

    def compose(self) -> ComposeResult:
        yield Header()
        yield RichLog(markup=True)
        yield Footer()

    def on_mount(self):
        self.render_messages()

    def render_messages(self):
        text_log = self.query_one(RichLog)
        text_log.clear()
        for level, text in self.messages:
            if level >= self.display_level:
                text_log.write(text)

    LEVEL_COLOUR = {
        logging.INFO: "blue",
        logging.ERROR: "red",
        logging.DEBUG: "grey53",
        logging.WARNING: "yellow",
        logging.CRITICAL: "bright_red",
    }

    def action_toggle_debug(self) -> None:
        if self.display_level == logging.INFO:
            self.display_level = logging.DEBUG
        else:
            self.display_level = logging.INFO

        self.render_messages()

    def emit(self, record: logging.LogRecord) -> None:
        """Invoked by logging."""
        text = Text.assemble(
            (f"{record.levelname:5s}", self.LEVEL_COLOUR[record.levelno]),
            " ",
            (f"{record.name:12s}", "sea_green3"),
            " ",
            self.format(record),
        )
        # preserve for later
        self.messages.append((record.levelno, text))

        if record.levelno < self.display_level:
            return

        try:
            text_log = self.query_one(RichLog)
            text_log.write(text)
        except NoMatches:
            pass
