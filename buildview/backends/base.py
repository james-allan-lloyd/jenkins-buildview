import abc
from dataclasses import dataclass
from typing import AsyncContextManager

import httpx

PATH_SEPARATOR = " » "


@dataclass
class JobEntry:
    name: str
    url: str
    path: str


@dataclass
class BuildRef:
    """Opaque identifier for the current latest build/run of a job. Callers
    only ever compare it for equality (has a new build started?) and pass it
    back into other Backend calls."""

    id: str
    url: str


@dataclass
class JobStatus:
    display_name: str
    latest_build: BuildRef | None


class Backend(abc.ABC):
    """Isolates all server-specific HTTP calls and data shapes behind a
    common interface. `fetch_build_view()` normalizes a build/run into
    {id, name, status, startTimeMillis, endTimeMillis?, stages, complete},
    where `stages` is a recursive list of {id, name, state, children} and
    `state` is one of queued/running/paused/success/unstable/failure/aborted
    -- the vocabulary build_display.py and build_watch.py's ACTIVE_STATES
    already render/poll against, regardless of backend."""

    server_type: str

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def aclose(self) -> None:
        await self.client.aclose()

    @abc.abstractmethod
    async def validate(self) -> bool: ...

    @abc.abstractmethod
    async def fetch_jobs(self, base_url: str) -> list[JobEntry]: ...

    @abc.abstractmethod
    async def get_job_status(self, job_url: str) -> JobStatus: ...

    @abc.abstractmethod
    async def trigger_build(self, job_url: str) -> None: ...

    @abc.abstractmethod
    async def fetch_build_view(self, build_ref: BuildRef) -> dict: ...

    @abc.abstractmethod
    async def fetch_stage_states(self, build_ref: BuildRef) -> list[dict]:
        """Cheap poll for stage state only, used by the 1s inner loop that
        watches a single in-progress stage -- deliberately separate from
        fetch_build_view so that loop doesn't have to pay for the heavier
        full-build fetch on every tick."""
        ...

    @abc.abstractmethod
    def stream_stage_log(self, build_ref: BuildRef, node_id: str) -> AsyncContextManager[httpx.Response]: ...
