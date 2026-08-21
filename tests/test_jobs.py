from buildview.backends.base import JobEntry
from buildview.jobs import filter_jobs


def test_filter_jobs_matches_case_insensitive_substring_anywhere_in_path():
    jobs = [
        JobEntry(name="main", url="u1", path="org » repo » main"),
        JobEntry(name="feature-x", url="u2", path="org » repo » feature-x"),
        JobEntry(name="other", url="u3", path="org » other-repo » main"),
    ]

    assert filter_jobs(jobs, "REPO") == jobs
    assert filter_jobs(jobs, "feature") == [jobs[1]]
    assert filter_jobs(jobs, "") == jobs
    assert filter_jobs(jobs, "nonexistent") == []
