import httpx
import pytest

from buildview.backends.awx import AWXBackend
from buildview.backends.base import BuildRef, JobEntry

BASE = "https://awx.example.com"


def make_backend(routes: dict) -> AWXBackend:
    def handler(request):
        path = request.url.path
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404)

    client = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    return AWXBackend(client)


@pytest.mark.asyncio
async def test_validate_returns_true_for_200():
    backend = AWXBackend(
        httpx.AsyncClient(
            base_url=BASE,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"id": 1, "username": "alice"})
            ),
        )
    )
    try:
        assert await backend.validate() is True
    finally:
        await backend.aclose()


@pytest.mark.asyncio
async def test_validate_returns_false_for_401():
    backend = AWXBackend(
        httpx.AsyncClient(
            base_url=BASE, transport=httpx.MockTransport(lambda r: httpx.Response(401))
        )
    )
    try:
        assert await backend.validate() is False
    finally:
        await backend.aclose()


@pytest.mark.asyncio
async def test_fetch_jobs_labels_by_organization_and_follows_pagination():
    call_count = {"n": 0}

    def handler(request):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "next": "/api/v2/job_templates/?page=2",
                    "results": [
                        {
                            "name": "deploy-prod",
                            "url": "/api/v2/job_templates/1/",
                            "summary_fields": {"organization": {"name": "Infra"}},
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "next": None,
                "results": [
                    {
                        "name": "no-org-template",
                        "url": "/api/v2/job_templates/2/",
                        "summary_fields": {},
                    }
                ],
            },
        )

    backend = AWXBackend(httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler)))
    try:
        jobs = await backend.fetch_jobs(BASE)
    finally:
        await backend.aclose()

    assert call_count["n"] == 2
    assert jobs == [
        JobEntry(name="deploy-prod", url="/api/v2/job_templates/1/", path="Infra » deploy-prod"),
        JobEntry(name="no-org-template", url="/api/v2/job_templates/2/", path="no-org-template"),
    ]


@pytest.mark.asyncio
async def test_get_job_status_reads_last_job_from_summary_fields():
    backend = make_backend(
        {
            "/api/v2/job_templates/1/": {
                "name": "deploy-prod",
                "related": {"last_job": "/api/v2/jobs/42/"},
                "summary_fields": {"last_job": {"id": 42, "status": "successful"}},
            }
        }
    )
    try:
        status = await backend.get_job_status("/api/v2/job_templates/1/")
    finally:
        await backend.aclose()

    assert status.display_name == "deploy-prod"
    assert status.latest_build == BuildRef(id="42", url="/api/v2/jobs/42/")


@pytest.mark.asyncio
async def test_get_job_status_latest_build_is_none_when_never_launched():
    backend = make_backend(
        {"/api/v2/job_templates/1/": {"name": "deploy-prod", "summary_fields": {}}}
    )
    try:
        status = await backend.get_job_status("/api/v2/job_templates/1/")
    finally:
        await backend.aclose()

    assert status.latest_build is None


@pytest.mark.asyncio
async def test_trigger_build_posts_to_launch_endpoint():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(201, json={"job": 43})

    backend = AWXBackend(httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler)))
    try:
        await backend.trigger_build("/api/v2/job_templates/1/")
    finally:
        await backend.aclose()

    assert seen["method"] == "POST"
    assert seen["path"] == "/api/v2/job_templates/1/launch/"


@pytest.mark.parametrize(
    "awx_status,expected_state,expected_top_status,complete",
    [
        ("new", "queued", "IN_PROGRESS", False),
        ("pending", "queued", "IN_PROGRESS", False),
        ("waiting", "queued", "IN_PROGRESS", False),
        ("running", "running", "IN_PROGRESS", False),
        ("successful", "success", "SUCCESS", True),
        ("failed", "failure", "FAILURE", True),
        ("error", "failure", "FAILURE", True),
        ("canceled", "aborted", "ABORTED", True),
    ],
)
@pytest.mark.asyncio
async def test_fetch_build_view_maps_awx_status_vocabulary(
    awx_status, expected_state, expected_top_status, complete
):
    job_json = {
        "id": 42,
        "name": "deploy-prod",
        "status": awx_status,
        "created": "2026-08-21T10:00:00Z",
        "started": "2026-08-21T10:00:01Z",
        "finished": "2026-08-21T10:05:00Z" if complete else None,
    }
    backend = AWXBackend(
        httpx.AsyncClient(
            base_url=BASE,
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=job_json)),
        )
    )
    build_ref = BuildRef(id="42", url="/api/v2/jobs/42/")
    try:
        view = await backend.fetch_build_view(build_ref)
    finally:
        await backend.aclose()

    assert view["id"] == "42"
    assert view["name"] == "deploy-prod"
    assert view["status"] == expected_top_status
    assert view["complete"] is complete
    assert view["stages"] == [
        {"id": "output", "name": "Output", "state": expected_state, "children": []}
    ]
    assert view["startTimeMillis"] == 1787306401000
    if complete:
        assert view["endTimeMillis"] == 1787306700000
    else:
        assert "endTimeMillis" not in view


@pytest.mark.asyncio
async def test_stream_stage_log_reassembles_stdout_from_job_events():
    # AWX's /stdout/ endpoint only reflects a job's output once it has
    # finished, not while it's still running -- job_events is what's
    # populated live, event by event, so that's what stream_stage_log
    # reads from instead. Two pages, to also exercise pagination.
    seen_paths = []
    call_count = {"n": 0}

    def handler(request):
        seen_paths.append(request.url.path)
        call_count["n"] += 1
        if call_count["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "next": "/api/v2/jobs/42/job_events/?order_by=counter&page=2",
                    "results": [
                        {"counter": 1, "stdout": "PLAY [demo] ***"},
                        {"counter": 2, "stdout": ""},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={"next": None, "results": [{"counter": 3, "stdout": "ok: [localhost]"}]},
        )

    backend = AWXBackend(httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler)))
    build_ref = BuildRef(id="42", url="/api/v2/jobs/42/")
    try:
        async with backend.stream_stage_log(build_ref, "output") as response:
            text = "".join([chunk async for chunk in response.aiter_text()])
    finally:
        await backend.aclose()

    assert seen_paths == ["/api/v2/jobs/42/job_events/", "/api/v2/jobs/42/job_events/"]
    # empty-stdout events (e.g. non-output meta events) are skipped
    assert text == "PLAY [demo] ***\nok: [localhost]\n"
