from buildview.backends.base import JobEntry


def filter_jobs(jobs: list[JobEntry], query: str) -> list[JobEntry]:
    query = query.strip().lower()
    if not query:
        return jobs
    return [job for job in jobs if query in job.path.lower()]
