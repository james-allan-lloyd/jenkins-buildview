import asyncio
import json
from typing import AsyncContextManager

import httpx

from buildview.backends.base import Backend, BuildRef, JobEntry, JobStatus, PATH_SEPARATOR


def _api_json_url(url: str) -> str:
    if not url.endswith("/"):
        url += "/"
    return url + "api/json"


async def _fetch_jobs_recursive(
    client: httpx.AsyncClient, url: str, path_parts: list[str]
) -> list[JobEntry]:
    response = await client.get(_api_json_url(url), params={"tree": "jobs[name,url,color]"})
    data = response.json()

    leaves: list[JobEntry] = []
    folder_fetches = []

    for job in data.get("jobs", []):
        job_path = path_parts + [job["name"]]
        if "color" in job:
            leaves.append(
                JobEntry(name=job["name"], url=job["url"], path=PATH_SEPARATOR.join(job_path))
            )
        else:
            folder_fetches.append(_fetch_jobs_recursive(client, job["url"], job_path))

    if folder_fetches:
        for nested in await asyncio.gather(*folder_fetches):
            leaves.extend(nested)

    return leaves


class JenkinsBackend(Backend):
    server_type = "jenkins"

    async def validate(self) -> bool:
        try:
            response = await self.client.get("/whoAmI/api/json", timeout=10)
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def fetch_jobs(self, base_url: str) -> list[JobEntry]:
        """Recursively fetch all buildable jobs under `base_url`, including
        those nested in folders and multibranch pipelines."""
        return await _fetch_jobs_recursive(self.client, base_url, [])

    async def get_job_status(self, job_url: str) -> JobStatus:
        response = await self.client.get(job_url + "/api/json?tree=lastBuild[url],fullDisplayName")
        try:
            data = response.json()
        except json.JSONDecodeError:
            raise Exception(f"Couldn't decode data: {response.content}") from None

        last_build = data.get("lastBuild")
        latest_build = BuildRef(id=last_build["url"], url=last_build["url"]) if last_build else None
        return JobStatus(display_name=data["fullDisplayName"], latest_build=latest_build)

    async def trigger_build(self, job_url: str) -> None:
        await self.client.post(job_url + "/build?delay=0sec")

    async def fetch_build_view(self, build_ref: BuildRef) -> dict:
        """Combine the core Jenkins build API (name/status/timing, which the
        pipeline-graph-view plugin doesn't provide) with its stages/tree
        endpoint (stage structure) into the normalized shape."""
        build_response = await self.client.get(
            build_ref.url + "/api/json",
            params={"tree": "id,displayName,result,building,timestamp,duration"},
        )
        build_json = build_response.json()

        tree_response = await self.client.get(build_ref.url + "/stages/tree")
        tree_json = tree_response.json()["data"]

        status = "IN_PROGRESS" if build_json["building"] else (build_json["result"] or "UNKNOWN")

        build_view = {
            "id": build_json["id"],
            "name": build_json["displayName"],
            "status": status,
            "startTimeMillis": build_json["timestamp"],
            "stages": tree_json["stages"],
            "complete": tree_json["complete"],
        }
        if not build_json["building"]:
            build_view["endTimeMillis"] = build_json["timestamp"] + build_json["duration"]
        return build_view

    async def fetch_stage_states(self, build_ref: BuildRef) -> list[dict]:
        tree_response = await self.client.get(build_ref.url + "/stages/tree")
        return tree_response.json()["data"]["stages"]

    def stream_stage_log(self, build_ref: BuildRef, node_id: str) -> AsyncContextManager[httpx.Response]:
        return self.client.stream(
            "GET", build_ref.url + "/stages/log", params={"nodeId": node_id}
        )
