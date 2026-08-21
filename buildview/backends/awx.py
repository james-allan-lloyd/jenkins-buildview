from typing import AsyncContextManager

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
        return self.client.stream(
            "GET", build_ref.url.rstrip("/") + "/stdout/", params={"format": "ansi"}
        )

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
