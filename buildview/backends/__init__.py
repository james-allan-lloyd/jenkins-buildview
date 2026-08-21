from buildview.backends.awx import AWXBackend
from buildview.backends.base import Backend, BuildRef, JobEntry, JobStatus
from buildview.backends.jenkins import JenkinsBackend

_REGISTRY: dict[str, type[Backend]] = {
    JenkinsBackend.server_type: JenkinsBackend,
    AWXBackend.server_type: AWXBackend,
}


def get_backend_class(server_type: str) -> type[Backend]:
    try:
        return _REGISTRY[server_type]
    except KeyError:
        raise ValueError(f"Unknown server type: {server_type!r}") from None


__all__ = [
    "Backend",
    "BuildRef",
    "JobEntry",
    "JobStatus",
    "JenkinsBackend",
    "AWXBackend",
    "get_backend_class",
]
