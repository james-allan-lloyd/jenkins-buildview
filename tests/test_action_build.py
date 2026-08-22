from pathlib import Path

from textual.app import App
from textual.widgets import Tree

from buildview.backends.base import Backend, JobStatus
from buildview.screens.build_watch import BuildWatchScreen

CSS_PATH = str(Path(__file__).resolve().parents[1] / "buildview" / "buildview.tcss")


class FakeBuildBackend(Backend):
    """Stubs only what BuildWatchScreen touches before a stage is ever
    reached: the always-on job-status poll, and trigger_build itself.
    latest_build always being None keeps that poll from ever calling
    update_build(), so it can't interfere with these tests."""

    def __init__(self):
        self.trigger_calls: list[str] = []
        self.trigger_error: Exception | None = None

    async def validate(self):
        return True

    async def fetch_jobs(self, base_url):
        return []

    async def get_job_status(self, job_url):
        return JobStatus(display_name="fake-job", latest_build=None)

    async def trigger_build(self, job_url):
        self.trigger_calls.append(job_url)
        if self.trigger_error is not None:
            raise self.trigger_error

    async def fetch_build_view(self, build_ref):
        raise NotImplementedError

    async def fetch_stage_states(self, build_ref):
        raise NotImplementedError

    def stream_stage_log(self, build_ref, node_id):
        raise NotImplementedError


class BuildWatchHostApp(App):
    CSS_PATH = CSS_PATH

    def __init__(self, backend: Backend):
        super().__init__()
        self._backend = backend

    async def on_mount(self) -> None:
        self.push_screen(
            BuildWatchScreen("http://fake/job/x", self._backend, "http://fake", allow_back=False)
        )


async def test_action_build_shows_pending_message_immediately():
    backend = FakeBuildBackend()
    app = BuildWatchHostApp(backend)
    async with app.run_test() as pilot:
        screen = app.screen
        tree = screen.query_one("#build_tree", Tree)

        await screen.action_build()
        await pilot.pause()

        assert "Getting build information" in str(tree.root.label)
        assert backend.trigger_calls == ["http://fake/job/x"]


async def test_action_build_shows_a_failure_message_if_triggering_errors():
    backend = FakeBuildBackend()
    backend.trigger_error = RuntimeError("boom")
    app = BuildWatchHostApp(backend)
    async with app.run_test() as pilot:
        screen = app.screen
        tree = screen.query_one("#build_tree", Tree)

        await screen.action_build()
        await pilot.pause()

        assert "Failed to trigger build" in str(tree.root.label)
        assert "boom" in str(tree.root.label)
