from textual.app import ComposeResult
from textual.message import Message
from textual.screen import ModalScreen
from textual.containers import Container, Grid
from textual.widgets import Button, Input, Label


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


class PasswordDialog(ModalScreen[str | None]):
    """Asks for a password. Dismissed with None if cancelled."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, question: str, error: str | None = None, **kwargs):
        self.question = question
        self.error = error
        super().__init__(classes="modal", **kwargs)

    def compose(self) -> ComposeResult:
        with Container(id="dialog"):
            yield Label(self.question, id="question", markup=False)
            yield Input(password=True, id="password")
            yield Label(self.error or "", id="error", markup=False)
            with Grid(id="actions"):
                yield Button("OK", variant="primary", id="confirm")
                yield Button("Cancel", variant="error", id="cancel")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.confirm()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "confirm":
            self.confirm()
        else:
            self.action_cancel()

    def confirm(self) -> None:
        if password := self.query_one("#password", Input).value:
            self.dismiss(password)

    def action_cancel(self) -> None:
        self.dismiss(None)
