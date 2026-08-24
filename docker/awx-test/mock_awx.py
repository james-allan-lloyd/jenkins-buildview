#!/usr/bin/env python3
"""Minimal fake AWX/AAP REST API -- just enough of it for buildview's
AWXBackend (see buildview/backends/awx.py) to talk to, so behaviour like
"does the console log appear while a job is still running, or only once
it's finished" can be reproduced and diagnosed without standing up the
real (heavy, multi-container) upstream AWX docker-compose stack.

This is NOT real AWX: no auth is checked (any username/password works,
mirroring the jenkins-test convenience setup), nothing is persisted, and
only the endpoints AWXBackend actually calls are implemented:

    GET  /api/v2/ping/                                    (server detection)
    GET  /api/v2/me/                                       (validate)
    GET  /api/v2/job_templates/?page_size=200               (job browser)
    GET  /api/v2/job_templates/<id>/                        (get_job_status)
    POST /api/v2/job_templates/<id>/launch/                 (trigger_build)
    GET  /api/v2/jobs/<id>/                                  (fetch_build_view)
    GET  /api/v2/jobs/<id>/stdout/?format=ansi               (unused by
         buildview now -- see below)
    GET  /api/v2/jobs/<id>/job_events/?order_by=counter       (stream_stage_log)

A launched job is simulated with a background thread that moves
pending -> running -> successful, appending one line of (ANSI-coloured)
output per second while running. Deliberately modelling the real-world AAP
behaviour that motivated this: /stdout/ only returns anything once the job
has finished (`status` terminal) -- it does NOT reflect partial output for
a running job -- while /job_events/ *is* populated event-by-event as the
job actually executes, same as real AWX/AAP and same as what its own UI
live-tails from. `AWXBackend.stream_stage_log` reads from /job_events/ for
exactly this reason (see the comment in buildview/backends/awx.py).

Usage:

    python3 docker/awx-test/mock_awx.py [port, default 8013]

Then in buildview: log in against http://localhost:<port>, check "This is
an Ansible Automation Platform (AWX) server" (or let auto-detect tick it
for you), any username/password.
"""

import json
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

LOCK = threading.Lock()

JOB_TEMPLATES = {
    1: {"id": 1, "name": "demo-job-template", "organization": "Demo Org"},
}

JOBS: dict[int, dict] = {}
LAST_JOB_FOR_TEMPLATE: dict[int, int] = {}
_next_job_id = 1

_TERMINAL_STATUSES = {"successful", "failed", "error", "canceled"}

# One "line" of simulated playbook output appended per second while the
# job is "running" -- includes raw ANSI colour codes, like a real AWX
# stdout stream, to also exercise buildview's ANSI decoding.
STDOUT_LINES = [
    "\r\nPLAY [demo] ********************************************************\r\n",
    "\r\n",
    "TASK [Gathering Facts] *********************************************\r\n",
    "\x1b[0;32mok: [localhost]\x1b[0m\r\n",
    "\r\n",
    "TASK [print a thing] ***********************************************\r\n",
    '\x1b[0;32mok: [localhost] => {\r\n    "msg": "hello from the mock AWX job"\r\n}\x1b[0m\r\n',
    "\r\n",
    "TASK [simulate work] ***********************************************\r\n",
    "\x1b[0;33mchanged: [localhost]\x1b[0m\r\n",
    "\r\n",
    "PLAY RECAP **************************************************\r\n",
    "\x1b[0;32mlocalhost                  : ok=3    changed=1    unreachable=0    failed=0\x1b[0m\r\n",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _run_job(job_id: int) -> None:
    time.sleep(1)
    with LOCK:
        JOBS[job_id]["status"] = "running"
        JOBS[job_id]["started"] = _now_iso()

    counter = 0
    for line in STDOUT_LINES:
        time.sleep(1)
        counter += 1
        with LOCK:
            JOBS[job_id]["stdout"] += line
            JOBS[job_id]["events"].append(
                {
                    "id": counter,
                    "counter": counter,
                    "event": "runner_on_ok",
                    "stdout": line.rstrip("\r\n"),
                    "created": _now_iso(),
                }
            )

    with LOCK:
        JOBS[job_id]["status"] = "successful"
        JOBS[job_id]["finished"] = _now_iso()


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _text(self, status: int, text: str) -> None:
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        parts = [p for p in path.split("/") if p]
        query = parse_qs(parsed.query)

        if path == "/":
            self._text(200, "mock awx")
            return

        if path == "/api/v2/ping/":
            self._json(200, {"version": "24.6.1", "instances": []})
            return

        if path == "/api/v2/me/":
            self._json(200, {"results": [{"id": 1, "username": "admin"}]})
            return

        if path == "/api/v2/job_templates/":
            with LOCK:
                results = [
                    {
                        "id": tpl["id"],
                        "name": tpl["name"],
                        "url": f"/api/v2/job_templates/{tpl['id']}/",
                        "summary_fields": {"organization": {"name": tpl["organization"]}},
                    }
                    for tpl in JOB_TEMPLATES.values()
                ]
            self._json(200, {"results": results, "next": None})
            return

        if path.startswith("/api/v2/job_templates/") and path.endswith("/"):
            template_id = int(parts[-1])
            tpl = JOB_TEMPLATES.get(template_id)
            if tpl is None:
                self._json(404, {"detail": "Not found."})
                return
            with LOCK:
                last_job_id = LAST_JOB_FOR_TEMPLATE.get(template_id)
            summary_fields = {"organization": {"name": tpl["organization"]}}
            related = {}
            if last_job_id is not None:
                summary_fields["last_job"] = {"id": last_job_id}
                related["last_job"] = f"/api/v2/jobs/{last_job_id}/"
            self._json(
                200,
                {
                    "id": tpl["id"],
                    "name": tpl["name"],
                    "summary_fields": summary_fields,
                    "related": related,
                },
            )
            return

        if path.startswith("/api/v2/jobs/") and path.endswith("/stdout/"):
            job_id = int(parts[-2])
            with LOCK:
                job = JOBS.get(job_id)
                # Modelling real AAP: nothing comes back here until the job
                # has actually finished, regardless of how much output has
                # already been produced.
                stdout = job["stdout"] if job and job["status"] in _TERMINAL_STATUSES else ""
            self._text(200, stdout)
            return

        if path.startswith("/api/v2/jobs/") and path.endswith("/job_events/"):
            job_id = int(parts[-2])
            with LOCK:
                job = JOBS.get(job_id)
                events = list(job["events"]) if job else []
            page_size = int(query.get("page_size", ["50"])[0])
            page = int(query.get("page", ["1"])[0])
            start = (page - 1) * page_size
            page_events = events[start : start + page_size]
            next_url = None
            if start + page_size < len(events):
                next_url = f"/api/v2/jobs/{job_id}/job_events/?order_by=counter&page_size={page_size}&page={page + 1}"
            self._json(200, {"results": page_events, "next": next_url})
            return

        if path.startswith("/api/v2/jobs/") and path.endswith("/"):
            job_id = int(parts[-1])
            with LOCK:
                job = JOBS.get(job_id)
            if job is None:
                self._json(404, {"detail": "Not found."})
                return
            self._json(
                200,
                {
                    "id": job["id"],
                    "name": job["name"],
                    "status": job["status"],
                    "created": job["created"],
                    "started": job["started"],
                    "finished": job["finished"],
                },
            )
            return

        self._json(404, {"detail": "Not found."})

    def do_POST(self):
        global _next_job_id
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]

        if path.startswith("/api/v2/job_templates/") and path.endswith("/launch/"):
            template_id = int(parts[-2])
            tpl = JOB_TEMPLATES.get(template_id)
            if tpl is None:
                self._json(404, {"detail": "Not found."})
                return
            with LOCK:
                job_id = _next_job_id
                _next_job_id += 1
                JOBS[job_id] = {
                    "id": job_id,
                    "name": f"{tpl['name']}-{job_id}",
                    "status": "pending",
                    "created": _now_iso(),
                    "started": None,
                    "finished": None,
                    "stdout": "",
                    "events": [],
                }
                LAST_JOB_FOR_TEMPLATE[template_id] = job_id
            threading.Thread(target=_run_job, args=(job_id,), daemon=True).start()
            self._json(201, {"id": job_id, "job": job_id})
            return

        self._json(404, {"detail": "Not found."})


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8013
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"Mock AWX API listening on http://localhost:{port}")
    print("Any username/password is accepted (no real auth check).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
