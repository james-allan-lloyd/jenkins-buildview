import httpx
import pytest

from buildview.backends.base import BuildRef, JobEntry
from buildview.backends.jenkins import JenkinsBackend

BASE = "https://jenkins.example.com"


def make_backend(routes: dict) -> JenkinsBackend:
    def handler(request):
        path = request.url.path
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404)

    client = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    return JenkinsBackend(client)


@pytest.mark.asyncio
async def test_fetch_jobs_returns_top_level_leaf_jobs():
    routes = {
        "/api/json": {
            "jobs": [
                {"name": "job1", "url": f"{BASE}/job/job1/", "color": "blue"},
            ]
        }
    }
    backend = make_backend(routes)
    try:
        jobs = await backend.fetch_jobs(BASE)
    finally:
        await backend.aclose()

    assert jobs == [JobEntry(name="job1", url=f"{BASE}/job/job1/", path="job1")]


@pytest.mark.asyncio
async def test_fetch_jobs_recurses_into_folders_and_multibranch_projects():
    routes = {
        "/api/json": {
            "jobs": [
                {"name": "folder1", "url": f"{BASE}/job/folder1/"},
                {"name": "job1", "url": f"{BASE}/job/job1/", "color": "blue"},
            ]
        },
        "/job/folder1/api/json": {
            "jobs": [
                {"name": "pipeline", "url": f"{BASE}/job/folder1/job/pipeline/"},
            ]
        },
        "/job/folder1/job/pipeline/api/json": {
            "jobs": [
                {
                    "name": "main",
                    "url": f"{BASE}/job/folder1/job/pipeline/job/main/",
                    "color": "blue",
                },
                {
                    "name": "feature-x",
                    "url": f"{BASE}/job/folder1/job/pipeline/job/feature-x/",
                    "color": "yellow",
                },
            ]
        },
    }

    backend = make_backend(routes)
    try:
        jobs = await backend.fetch_jobs(BASE)
    finally:
        await backend.aclose()

    paths = {job.path: job.url for job in jobs}
    assert paths == {
        "job1": f"{BASE}/job/job1/",
        "folder1 » pipeline » main": f"{BASE}/job/folder1/job/pipeline/job/main/",
        "folder1 » pipeline » feature-x": f"{BASE}/job/folder1/job/pipeline/job/feature-x/",
    }


@pytest.mark.asyncio
async def test_validate_returns_true_for_200():
    def handler(request):
        assert request.url.path == "/whoAmI/api/json"
        return httpx.Response(200, json={"name": "alice"})

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    try:
        assert await backend.validate() is True
    finally:
        await backend.aclose()


@pytest.mark.asyncio
async def test_validate_returns_false_for_401():
    backend = JenkinsBackend(
        httpx.AsyncClient(
            base_url=BASE, transport=httpx.MockTransport(lambda r: httpx.Response(401))
        )
    )
    try:
        assert await backend.validate() is False
    finally:
        await backend.aclose()


@pytest.mark.asyncio
async def test_validate_returns_false_on_network_error():
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    try:
        assert await backend.validate() is False
    finally:
        await backend.aclose()


@pytest.mark.asyncio
async def test_get_job_status_returns_display_name_and_latest_build():
    def handler(request):
        assert request.url.path == "/job/x/api/json"
        return httpx.Response(
            200,
            json={
                "fullDisplayName": "x #5",
                "lastBuild": {"url": f"{BASE}/job/x/5/"},
            },
        )

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    try:
        status = await backend.get_job_status(f"{BASE}/job/x")
    finally:
        await backend.aclose()

    assert status.display_name == "x #5"
    assert status.latest_build == BuildRef(id=f"{BASE}/job/x/5/", url=f"{BASE}/job/x/5/")


@pytest.mark.asyncio
async def test_get_job_status_latest_build_is_none_when_never_built():
    backend = JenkinsBackend(
        httpx.AsyncClient(
            base_url=BASE,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, json={"fullDisplayName": "x"})
            ),
        )
    )
    try:
        status = await backend.get_job_status(f"{BASE}/job/x")
    finally:
        await backend.aclose()

    assert status.latest_build is None


@pytest.mark.asyncio
async def test_fetch_build_view_combines_core_build_api_and_stages_tree():
    def handler(request):
        if request.url.path == "/job/x/5/api/json":
            return httpx.Response(
                200,
                json={
                    "id": "5",
                    "displayName": "#5",
                    "result": "SUCCESS",
                    "building": False,
                    "timestamp": 1000,
                    "duration": 500,
                },
            )
        assert request.url.path == "/job/x/5/stages/tree"
        return httpx.Response(
            200,
            json={"data": {"complete": True, "stages": [{"id": "s1", "name": "Build", "state": "success", "children": []}]}},
        )

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    build_ref = BuildRef(id=f"{BASE}/job/x/5", url=f"{BASE}/job/x/5")
    try:
        view = await backend.fetch_build_view(build_ref)
    finally:
        await backend.aclose()

    assert view == {
        "id": "5",
        "name": "#5",
        "status": "SUCCESS",
        "startTimeMillis": 1000,
        "endTimeMillis": 1500,
        "stages": [{"id": "s1", "name": "Build", "state": "success", "children": []}],
        "complete": True,
    }


@pytest.mark.asyncio
async def test_fetch_build_view_in_progress_build_has_no_end_time():
    def handler(request):
        if request.url.path == "/job/x/5/api/json":
            return httpx.Response(
                200,
                json={
                    "id": "5",
                    "displayName": "#5",
                    "result": None,
                    "building": True,
                    "timestamp": 1000,
                    "duration": 0,
                },
            )
        return httpx.Response(200, json={"data": {"complete": False, "stages": []}})

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    build_ref = BuildRef(id=f"{BASE}/job/x/5", url=f"{BASE}/job/x/5")
    try:
        view = await backend.fetch_build_view(build_ref)
    finally:
        await backend.aclose()

    assert view["status"] == "IN_PROGRESS"
    assert "endTimeMillis" not in view


@pytest.mark.asyncio
async def test_fetch_stage_states_returns_stages_list():
    backend = JenkinsBackend(
        httpx.AsyncClient(
            base_url=BASE,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    200,
                    json={"data": {"complete": False, "stages": [{"id": "s1", "name": "Build", "state": "running", "children": []}]}},
                )
            ),
        )
    )
    build_ref = BuildRef(id=f"{BASE}/job/x/5", url=f"{BASE}/job/x/5")
    try:
        stages = await backend.fetch_stage_states(build_ref)
    finally:
        await backend.aclose()

    assert stages == [{"id": "s1", "name": "Build", "state": "running", "children": []}]


@pytest.mark.asyncio
async def test_trigger_build_posts_to_build_endpoint():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["query"] = request.url.query.decode()
        return httpx.Response(200)

    backend = JenkinsBackend(
        httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(handler))
    )
    try:
        await backend.trigger_build(f"{BASE}/job/x")
    finally:
        await backend.aclose()

    assert seen["method"] == "POST"
    assert seen["path"] == "/job/x/build"
    assert seen["query"] == "delay=0sec"
