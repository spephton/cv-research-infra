"""The whole path on one machine: API, wrapped task, collector, uploads, teardown.

Nothing is faked except the rented machine, which is a subprocess here.
"""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from cvr_api.app import create_app
from cvr_api.config import Settings

from .conftest import AUTH, DEV_TOKEN


@pytest.fixture
def server(tmp_path: Path, collector_wheel: Path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'e2e.db'}",
        auto_migrate=True,
        dev_token=DEV_TOKEN,
        orchestrator="local",
        reconcile_interval_seconds=0.2,
        artifact_dir=tmp_path / "artifacts",
        local_orchestrator_dir=tmp_path / "runs",
        collector_wheel=collector_wheel,
        public_url=url,
    )
    srv = uvicorn.Server(uvicorn.Config(create_app(settings), port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    with httpx.Client(base_url=url, headers=AUTH, timeout=10) as http:
        for _ in range(100):
            try:
                if http.get("/healthz").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.05)
        yield http, settings
    srv.should_exit = True
    thread.join(timeout=5)


def wait_for_end(http: httpx.Client, job_id: str, seconds: float = 30) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        job = http.get(f"/v1/jobs/{job_id}").json()
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.2)
    raise AssertionError(f"job did not end: {job}")


def test_a_submitted_job_runs_uploads_its_output_and_is_torn_down(server):
    http, settings = server
    spec = {
        "name": "e2e",
        "envs": {"GREETING": "hello from the job"},
        "setup": "echo setting up",
        "run": 'mkdir -p out/sub && echo "$GREETING" | tee out/sub/trace.txt',
        "collect": {"output_dir": "out", "host_facts": False},
        "max_runtime": "1m",
    }
    job_id = http.post("/v1/jobs", json={"spec": spec}).json()["id"]
    job = wait_for_end(http, job_id)

    assert job["state"] == "succeeded" and job["exit_code"] == 0, job
    assert sorted(a["path"] for a in job["artifacts"]) == ["logs/run.log", "output/sub/trace.txt"]
    trace = next(a for a in job["artifacts"] if a["path"].endswith("trace.txt"))
    link = http.get(f"/v1/jobs/{job_id}/artifacts/{trace['id']}").json()
    assert http.get(link["url"]).text == "hello from the job\n"
    assert "hello from the job" in http.get(f"/v1/jobs/{job_id}/logs").text
    assert job["torn_down_at"] and not any(settings.local_orchestrator_dir.iterdir())


def test_a_failing_command_fails_the_job_but_its_log_is_kept(server):
    http, _ = server
    spec = {"name": "e2e-fail", "run": "echo about to fail; exit 3", "max_runtime": "1m"}
    job_id = http.post("/v1/jobs", json={"spec": spec}).json()["id"]
    job = wait_for_end(http, job_id)
    assert (job["state"], job["exit_code"]) == ("failed", 3), job
    assert "about to fail" in http.get(f"/v1/jobs/{job_id}/logs").text


def test_cancelling_a_running_job_stops_its_command(server):
    http, _ = server
    spec = {
        "name": "e2e-cancel",
        "envs": {"X": "1"},
        "run": "echo started; sleep 120",
        "collect": {"host_facts": False},
        "max_runtime": "5m",
    }
    job_id = http.post("/v1/jobs", json={"spec": spec}).json()["id"]
    for _ in range(100):
        if http.get(f"/v1/jobs/{job_id}").json()["state"] == "running":
            break
        time.sleep(0.1)
    http.post(f"/v1/jobs/{job_id}/cancel")
    job = wait_for_end(http, job_id)
    assert job["state"] == "cancelled", job
