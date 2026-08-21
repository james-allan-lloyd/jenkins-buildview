from textual import events, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Input, Label, Static

from buildview.auth import Credentials, build_http_client
from buildview.backends import get_backend_class
from buildview.backends.detect import detect_server_type


class LoginScreen(Screen):
    """Prompts for a Jenkins or AWX server, username and API token/password,
    validates them, then hands the backend off to the app."""

    BINDINGS = [("enter", "submit", "Login")]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("Login", id="login_title"),
            Label("", id="login_error"),
            Input(placeholder="https://jenkins.example.com", id="server_input"),
            Input(placeholder="username", id="username_input"),
            Input(placeholder="API token / password", password=True, id="token_input"),
            Checkbox("This is an Ansible Automation Platform (AWX) server", id="awx_checkbox"),
            Label("", id="detect_status"),
            Button("Login", id="login_button", variant="primary"),
            id="login_form",
        )

    def on_mount(self) -> None:
        self.query_one("#server_input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "login_button":
            self.action_submit()

    def on_descendant_blur(self, event: events.DescendantBlur) -> None:
        if event.widget.id == "server_input":
            self.run_detection()

    @work(exclusive=True, group="detect_server_type")
    async def run_detection(self) -> None:
        server = self.query_one("#server_input", Input).value.strip().rstrip("/")
        status = self.query_one("#detect_status", Label)
        if not server:
            status.update("")
            return

        status.update("Detecting server type...")
        detected = await detect_server_type(server)
        checkbox = self.query_one("#awx_checkbox", Checkbox)
        if detected == "jenkins":
            checkbox.value = False
            status.update("Detected: Jenkins")
        elif detected == "awx":
            checkbox.value = True
            status.update("Detected: Ansible Automation Platform (AWX)")
        else:
            status.update("Couldn't auto-detect server type — check the box above if this is AWX")

    @work(exclusive=True)
    async def action_submit(self) -> None:
        server = self.query_one("#server_input", Input).value.strip().rstrip("/")
        username = self.query_one("#username_input", Input).value.strip()
        token = self.query_one("#token_input", Input).value.strip()
        server_type = "awx" if self.query_one("#awx_checkbox", Checkbox).value else "jenkins"
        error_label = self.query_one("#login_error", Label)

        if not server or not username or not token:
            error_label.update("Please fill in server, username and token")
            return

        error_label.update("Checking credentials...")
        client = build_http_client(server, username, token)
        backend = get_backend_class(server_type)(client)
        if await backend.validate():
            self.app.handle_login(
                Credentials(server=server, username=username, token=token, server_type=server_type),
                backend,
            )
        else:
            await backend.aclose()
            error_label.update("Login failed: invalid credentials or unreachable server")
