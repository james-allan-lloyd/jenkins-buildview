import contextlib
from typing import AsyncContextManager, AsyncIterator

import arrow
import httpx

from buildview.backends.base import Backend, BuildRef, JobEntry, JobStatus, PATH_SEPARATOR

# Maps AWX/AAP job "status" values onto the stage-state vocabulary shared
# with Jenkins (queued/running/paused/success/unstable/failure/aborted).
# AWX has no "unstable" equivalent; "error" (infra-level failure to even
# run the job) collapses into "failure" since build_display.py has no
# separate slot for it.
_STATE_MAP = {
    "new": "queued",
    "pending": "queued",
    "waiting": "queued",
    "running": "running",
    "successful": "success",
    "failed": "failure",
    "error": "failure",
    "canceled": "aborted",
}

_TERMINAL_STATUSES = {"successful", "failed", "error", "canceled"}

_TOP_STATUS_MAP = {
    "successful": "SUCCESS",
    "failed": "FAILURE",
    "error": "FAILURE",
    "canceled": "ABORTED",
}


def _to_millis(iso_timestamp: str) -> int:
    return arrow.get(iso_timestamp).int_timestamp * 1000


class AWXBackend(Backend):
    server_type = "awx"

    async def validate(self) -> bool:
        try:
            response = await self.client.get("/api/v2/me/", timeout=10)
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def fetch_jobs(self, base_url: str) -> list[JobEntry]:
        jobs: list[JobEntry] = []
        url: str | None = "/api/v2/job_templates/?page_size=200"
        while url:
            response = await self.client.get(url)
            data = response.json()
            for template in data.get("results", []):
                org = template.get("summary_fields", {}).get("organization", {}).get("name")
                path = (
                    f"{org}{PATH_SEPARATOR}{template['name']}" if org else template["name"]
                )
                jobs.append(JobEntry(name=template["name"], url=template["url"], path=path))
            url = data.get("next")
        return jobs

    async def get_job_status(self, job_url: str) -> JobStatus:
        response = await self.client.get(job_url)
        data = response.json()

        last_job = data.get("summary_fields", {}).get("last_job")
        latest_build = None
        if last_job is not None:
            latest_build = BuildRef(id=str(last_job["id"]), url=data["related"]["last_job"])
        return JobStatus(display_name=data["name"], latest_build=latest_build)

    async def trigger_build(self, job_url: str) -> None:
        await self.client.post(job_url.rstrip("/") + "/launch/")

    async def fetch_build_view(self, build_ref: BuildRef) -> dict:
        response = await self.client.get(build_ref.url)
        return self._build_view_from_job(response.json())

    async def fetch_stage_states(self, build_ref: BuildRef) -> list[dict]:
        return (await self.fetch_build_view(build_ref))["stages"]

    def stream_stage_log(self, build_ref: BuildRef, node_id: str) -> AsyncContextManager[httpx.Response]:
        """AWX's /stdout/ endpoint only serves the fully consolidated log
        once a job has finished -- it doesn't reflect partial output while
        a job is still running, unlike Jenkins' equivalent. `job_events`
        (the same source AWX's own UI live-tails from) is populated
        event-by-event as the job actually executes, so that's what's
        polled here instead. The full text is reassembled from scratch on
        every call (there's no cheap "since last time" fetch across
        separate stream_stage_log calls) and handed back wrapped in a
        Response so callers can keep diffing against it exactly like the
        Jenkins backend's real streamed response."""

        @contextlib.asynccontextmanager
        async def _stream() -> AsyncIterator[httpx.Response]:
            text = await self._fetch_stdout_from_job_events(build_ref)
            yield httpx.Response(200, text=text)

        return _stream()

    async def _fetch_stdout_from_job_events(self, build_ref: BuildRef) -> str:
        pieces: list[str] = []
        url: str | None = build_ref.url.rstrip("/") + "/job_events/"
        params: dict | None = {"order_by": "counter", "page_size": 200}
        while url:
            response = await self.client.get(url, params=params)
            data = response.json()
            for event in data.get("results", []):
                stdout = event.get("stdout")
                if stdout:
                    pieces.append(stdout)
            url = data.get("next")
            params = None  # `next` is a full URL, already carrying query params
        return "\n".join(pieces) + ("\n" if pieces else "")

    def _build_view_from_job(self, data: dict) -> dict:
        awx_status = data["status"]
        state = _STATE_MAP.get(awx_status, "running")
        complete = awx_status in _TERMINAL_STATUSES
        top_status = "IN_PROGRESS" if not complete else _TOP_STATUS_MAP[awx_status]

        build_view = {
            "id": str(data["id"]),
            "name": data.get("name") or f"#{data['id']}",
            "status": top_status,
            "startTimeMillis": _to_millis(data.get("started") or data["created"]),
            "stages": [{"id": "output", "name": "Output", "state": state, "children": []}],
            "complete": complete,
        }
        if complete and data.get("finished"):
            build_view["endTimeMillis"] = _to_millis(data["finished"])
        return build_view
