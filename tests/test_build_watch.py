from types import SimpleNamespace

import httpx
from rich.text import Text

from buildview.backends.base import BuildRef
from buildview.backends.jenkins import JenkinsBackend
from buildview.screens.build_watch import BuildWatchScreen


class FakeConsole:
    def __init__(self):
        self.appended = []
        self.titles = []

    def append(self, text):
        self.appended.append(text)

    def clear(self):
        self.appended = []

    def set_title(self, title=None):
        self.titles.append(title)

    def push_focus(self, prev_focus):
        pass


def make_screen(client: httpx.AsyncClient, fake_console: FakeConsole) -> BuildWatchScreen:
    backend = JenkinsBackend(client)
    screen = BuildWatchScreen("http://fake/job/x", backend, "http://fake", allow_back=False)
    screen.latest_build_ref = BuildRef(id="http://fake/job/x/1", url="http://fake/job/x/1")
    screen.query_one = lambda *a, **k: fake_console
    return screen


def _rendered_plain(fake_console: FakeConsole) -> str:
    return "".join(piece.plain for piece in fake_console.appended)


async def test_tail_stage_log_merges_growing_log_across_polls():
    full_text = "".join(f"line {i}\n" for i in range(2000))
    growth_points = [500, 3000, 8000, len(full_text)]
    call_count = {"n": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        cutoff = growth_points[min(call_count["n"] - 1, len(growth_points) - 1)]
        text = full_text[:cutoff]
        chunk_size = 137  # deliberately misaligned with growth_points, to
        # exercise the case where a chunk straddles the already-seen boundary

        async def gen():
            for i in range(0, len(text), chunk_size):
                yield text[i : i + chunk_size].encode()

        return httpx.Response(200, content=gen())

    fake_console = FakeConsole()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://fake")
    screen = make_screen(client, fake_console)
    screen.viewing_stage_id = "n1"

    try:
        for cutoff in growth_points:
            await screen._tail_stage_log("n1")
            assert screen.log_cache["n1"] == full_text[:cutoff]

        # growth_points' cutoffs don't all land on a line boundary, so
        # rendering of a still-incomplete trailing line is deliberately held
        # back until it's confirmed complete -- only check the fully
        # rendered result once every poll (including the final, complete
        # one) has happened.
        assert _rendered_plain(fake_console) == full_text
    finally:
        await client.aclose()


async def test_tail_stage_log_does_not_append_when_viewing_a_different_stage():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="hello world\n")),
        base_url="http://fake",
    )
    screen = make_screen(client, fake_console)
    screen.viewing_stage_id = "other-stage"

    try:
        await screen._tail_stage_log("n1")
        assert screen.log_cache["n1"] == "hello world\n"
        assert fake_console.appended == []
    finally:
        await client.aclose()


async def test_tail_stage_log_only_appends_the_new_suffix_when_cache_is_warm():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="abc\ndef\n")),
        base_url="http://fake",
    )
    screen = make_screen(client, fake_console)
    screen.viewing_stage_id = "n1"
    screen.log_cache["n1"] = "abc\n"

    try:
        await screen._tail_stage_log("n1")
        assert screen.log_cache["n1"] == "abc\ndef\n"
        assert _rendered_plain(fake_console) == "def\n"
    finally:
        await client.aclose()


async def test_consume_ansi_chunk_applies_ansi_colour_styling():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)

    try:
        decoded = screen._consume_ansi_chunk("n1", "plain \x1b[32mgreen\x1b[0m text\n")
        assert decoded is not None
        assert decoded.plain == "plain green text\n"
        # Confirm the "green" portion carries an actual colour style, not
        # just plain text with the escape codes stripped.
        styled_spans = [s for s in decoded.spans if s.style]
        assert styled_spans
        assert decoded.plain[styled_spans[0].start : styled_spans[0].end] == "green"
    finally:
        await client.aclose()


async def test_consume_ansi_chunk_holds_back_an_incomplete_trailing_line():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)

    try:
        # No newline yet -- Jenkins might still be mid-way through writing
        # this line, so nothing should be decoded/rendered for it yet.
        decoded = screen._consume_ansi_chunk("n1", "still being written")
        assert decoded is None
        assert screen._ansi_pending["n1"] == "still being written"

        # The rest of the line arrives, completing it.
        decoded = screen._consume_ansi_chunk("n1", " ...done\n")
        assert decoded is not None
        assert decoded.plain == "still being written ...done\n"
        assert screen._ansi_pending["n1"] == ""
    finally:
        await client.aclose()


async def test_flush_ansi_pending_decodes_a_final_line_with_no_trailing_newline():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)

    try:
        assert screen._consume_ansi_chunk("n1", "last line, no newline") is None

        decoded = screen._flush_ansi_pending("n1")
        assert decoded is not None
        assert decoded.plain == "last line, no newline"
        assert "n1" not in screen._ansi_pending
        assert [p.plain for p in screen.rendered_cache["n1"]] == ["last line, no newline"]
    finally:
        await client.aclose()


async def test_selecting_a_finished_stage_shows_its_cached_log_and_stops_following():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)
    screen.current_stage_id = "running-stage"
    screen.log_cache["finished-stage"] = "some finished output\n"
    screen.rendered_cache["finished-stage"] = [Text("some finished output\n")]

    try:
        node = SimpleNamespace(data={"id": "finished-stage", "name": "Finished Stage"})
        screen.on_tree_node_selected(SimpleNamespace(node=node))

        assert screen.following_latest is False
        assert screen.viewing_stage_id == "finished-stage"
        assert _rendered_plain(fake_console) == "some finished output\n"
    finally:
        await client.aclose()


async def test_show_stage_log_lazily_fetches_an_uncached_non_live_stage():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)
    screen.current_stage_id = None  # nothing currently live

    fetched = []
    screen._fetch_stage_log_once = lambda node_id: fetched.append(node_id)

    try:
        screen.show_stage_log({"id": "old-stage", "name": "Old Stage"})
        assert fetched == ["old-stage"]
        assert screen.viewing_stage_id == "old-stage"
    finally:
        await client.aclose()


async def test_show_stage_log_does_not_fetch_the_stage_already_being_tailed():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)
    screen.current_stage_id = "live-stage"

    fetched = []
    screen._fetch_stage_log_once = lambda node_id: fetched.append(node_id)

    try:
        screen.show_stage_log({"id": "live-stage", "name": "Live Stage"})
        # watch_stage()'s own polling loop is already tailing this stage --
        # a separate one-off fetch here would just race it.
        assert fetched == []
    finally:
        await client.aclose()


async def test_show_stage_log_does_not_refetch_an_already_cached_stage():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)
    screen.current_stage_id = None
    screen.log_cache["old-stage"] = "already downloaded\n"
    screen.rendered_cache["old-stage"] = [Text("already downloaded\n")]

    fetched = []
    screen._fetch_stage_log_once = lambda node_id: fetched.append(node_id)

    try:
        screen.show_stage_log({"id": "old-stage", "name": "Old Stage"})
        assert fetched == []
        assert _rendered_plain(fake_console) == "already downloaded\n"
    finally:
        await client.aclose()


async def test_selecting_the_running_stage_resumes_following():
    fake_console = FakeConsole()
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)), base_url="http://fake"
    )
    screen = make_screen(client, fake_console)
    screen.current_stage_id = "running-stage"
    screen.following_latest = False
    screen.log_cache["running-stage"] = "live output so far\n"
    screen.rendered_cache["running-stage"] = [Text("live output so far\n")]

    try:
        node = SimpleNamespace(data={"id": "running-stage", "name": "Running Stage"})
        screen.on_tree_node_selected(SimpleNamespace(node=node))

        assert screen.following_latest is True
        assert screen.viewing_stage_id == "running-stage"
    finally:
        await client.aclose()
