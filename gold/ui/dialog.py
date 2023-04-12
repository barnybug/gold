from textual.app import ComposeResult
from textual.message import Message
from textual.screen import ModalScreen
from textual.containers import Grid
from textual.widgets import Button, Label


class Dialog(ModalScreen):
    BINDINGS = [
        ("enter, o, q, ctrl+c", "confirm", "Confirm"),
        ("escape, c", "app.pop_screen", "Cancel"),
    ]

    class Confirm(Message):
        def __init__(self, dialog: "Dialog"):
            super().__init__()
            self.dialog = dialog

    def __init__(self, question: str, **kwargs):
        self.question = question
        super().__init__(classes="modal", **kwargs)

    def compose(self) -> ComposeResult:
        with Grid(id="grid"):
            yield Label(self.question, id="question")
            yield Button("[u]O[/]K", variant="primary", id="confirm")
            yield Button("[u]C[/]ancel", variant="error", id="cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "confirm":
            self.action_confirm()
        else:
            self.app.pop_screen()

    def action_confirm(self):
        self.app.pop_screen()
        self.app.screen.post_message(self.Confirm(dialog=self))
