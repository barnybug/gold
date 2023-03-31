from textual.app import ComposeResult
from textual.message import Message
from textual.screen import ModalScreen
from textual.containers import Grid
from textual.widgets import Button, Label


class Dialog(ModalScreen):
    BINDINGS = [
        ("enter, o, q, ctrl+c", "confirm", "Confirm"),
        ("escape, c", "cancel", "Cancel"),
    ]

    class Confirm(Message):
        pass

    def __init__(self, question: str, **kwargs):
        self.question = question
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        yield Grid(
            Label(self.question, id="question"),
            Button("[u]O[/]K", variant="primary", id="confirm"),
            Button("[u]C[/]ancel", variant="error", id="cancel"),
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "confirm":
            self.action_confirm()
        else:
            self.action_cancel()

    def action_confirm(self):
        self.app.pop_screen()
        self.app.screen.post_message(self.Confirm())

    def action_cancel(self):
        self.app.pop_screen()
