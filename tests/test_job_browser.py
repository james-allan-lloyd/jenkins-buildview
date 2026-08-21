from pathlib import Path

from textual.app import App

from buildview.app import JenkinsBuildViewApp
from buildview.backends.base import JobEntry
from buildview.screens.confirm import ConfirmScreen
from buildview.screens.job_browser import JobBrowserScreen
from buildview.screens.login import LoginScreen

# Textual resolves a relative CSS_PATH against the module of the class that
# defines it -- since this app lives in tests/, not buildview/, it needs an
# absolute override (same approach as tests/integration's WatchApp).
CSS_PATH = str(Path(__file__).resolve().parent.parent / "buildview" / "buildview.tcss")


class FakeBackend:
    def __init__(self):
        self.closed = False

    async def fetch_jobs(self, base_url):
        return [JobEntry(name="demo", url="https://example.com/job/demo", path="demo")]

    async def aclose(self):
        self.closed = True


class FakeCredentialStore:
    def __init__(self):
        self.cleared = False

    def clear(self):
        self.cleared = True


class LoggedInApp(App):
    """Drops straight into the job browser screen with a fake backend and
    credential store, so logout can be exercised without touching the real
    filesystem or network.

    Deliberately does NOT subclass JenkinsBuildViewApp: Textual dispatches
    on_mount() to every class in the MRO that defines one (mixin-style, not
    standard Python override), so subclassing it would run its real
    on_mount() -- and thus the real login flow -- alongside this one. Instead
    the real logout() implementation is reused directly as an unbound
    function, since it doesn't rely on that dispatch quirk."""

    CSS_PATH = CSS_PATH

    logout = JenkinsBuildViewApp.logout

    def __init__(self):
        super().__init__()
        self.backend = FakeBackend()
        self.server_url = "https://example.com"
        self.credential_store = FakeCredentialStore()

    async def on_mount(self) -> None:
        self.push_screen(JobBrowserScreen())


async def test_escape_shows_a_confirmation_dialog():
    app = LoggedInApp()
    async with app.run_test() as pilot:
        await pilot.press("escape")
        assert isinstance(app.screen, ConfirmScreen)


async def test_cancelling_the_confirmation_stays_logged_in():
    app = LoggedInApp()
    async with app.run_test() as pilot:
        await pilot.press("escape")
        await pilot.click("#cancel_button")

        assert isinstance(app.screen, JobBrowserScreen)
        assert app.credential_store.cleared is False
        assert app.backend is not None
        assert app.backend.closed is False


async def test_confirming_logs_out_and_returns_to_login():
    app = LoggedInApp()
    async with app.run_test() as pilot:
        backend = app.backend
        await pilot.press("escape")
        await pilot.click("#confirm_button")

        assert isinstance(app.screen, LoginScreen)
        assert app.credential_store.cleared is True
        assert backend.closed is True
        assert app.backend is None
        assert app.server_url is None


async def test_l_key_also_triggers_the_confirmation():
    """"l" is a plain character key, so -- same as the pre-existing "q"
    binding -- it only fires when focus isn't on the search Input (which
    would otherwise just type the letter). Move focus to the job list
    first, as a user would via the down arrow."""
    app = LoggedInApp()
    async with app.run_test() as pilot:
        await pilot.pause()  # let the load_jobs() worker populate the list
        await pilot.press("down")
        await pilot.press("l")
        assert isinstance(app.screen, ConfirmScreen)
