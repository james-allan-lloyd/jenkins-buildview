from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ConfirmScreen(ModalScreen[bool]):
    """A modal Yes/No prompt. Dismisses with True if confirmed, False if
    cancelled (including via Escape)."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, message: str, confirm_label: str = "Confirm"):
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static(self.message, id="confirm_message"),
            Horizontal(
                Button(self.confirm_label, id="confirm_button", variant="error"),
                Button("Cancel", id="cancel_button", variant="primary"),
                id="confirm_buttons",
            ),
            id="confirm_dialog",
        )

    def on_mount(self) -> None:
        self.query_one("#cancel_button", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm_button")

    def action_cancel(self) -> None:
        self.dismiss(False)
