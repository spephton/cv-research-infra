from __future__ import annotations

import datetime as dt

from cvr_api.db import Job
from cvr_api.orchestrator import Phase, RunStatus

from .conftest import AUTH, run_token, submit


def state(client, job_id: str) -> dict:
    return client.get(f"/v1/jobs/{job_id}", headers=AUTH).json()


def tick(app) -> None:
    app.state.reconciler.tick()


def backdate(app, job_id: str, **fields) -> None:
    with app.state.sessions.begin() as db:
        job = db.get(Job, job_id)
        for name, value in fields.items():
            setattr(job, name, value)


def test_a_job_runs_and_only_finishes_once_its_machine_is_gone(app, client, orch):
    job = submit(client)
    assert job["state"] == "launching"
    tick(app)
    assert state(client, job["id"])["state"] == "launching"

    orch.status = RunStatus(Phase.RUNNING)
    tick(app)
    assert state(client, job["id"])["state"] == "running"

    orch.status = RunStatus(Phase.SUCCEEDED)
    orch.teardown_works = False
    tick(app)
    stuck = state(client, job["id"])
    assert (stuck["state"], stuck["outcome"]) == ("tearing_down", "succeeded")
    assert orch.teardowns == ["cvr-" + job["id"].removeprefix("job-")]

    orch.alive.clear()
    tick(app)
    done = state(client, job["id"])
    assert done["state"] == "succeeded" and done["torn_down_at"]
    assert [e["kind"] for e in done["events"]] == ["submitted", "running", "succeeded", "torn_down"]


def test_teardown_is_retried_and_a_slow_one_is_flagged(app, client, orch):
    job = submit(client)
    orch.status = RunStatus(Phase.FAILED, "exit code 3")
    orch.teardown_works = False
    tick(app)
    tick(app)
    assert len(orch.teardowns) == 1  # not hammered every tick
    long_ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=15)
    backdate(app, job["id"], teardown_requested_at=long_ago, teardown_started_at=long_ago)
    tick(app)
    assert len(orch.teardowns) == 2
    stuck = state(client, job["id"])
    assert stuck["state"] == "tearing_down" and stuck["reason"] == "exit code 3"
    assert "may still be billing" in stuck["attention"]
    active = client.get("/v1/jobs?state=active", headers=AUTH).json()["jobs"]
    assert [j["id"] for j in active] == [job["id"]]


def test_a_job_past_its_max_runtime_is_stopped_and_torn_down(app, client, orch):
    job = submit(client, max_runtime="10m")
    orch.status = RunStatus(Phase.RUNNING)
    tick(app)
    backdate(app, job["id"], started_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=11))
    tick(app)
    done = state(client, job["id"])
    assert done["state"] == "failed" and "max_runtime" in done["reason"]
    assert orch.alive == set()


def test_a_machine_that_never_starts_is_given_up_on(app, client, orch):
    job = submit(client)
    backdate(app, job["id"], created_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))
    tick(app)
    done = state(client, job["id"])
    assert done["state"] == "failed" and "no machine" in done["reason"]
    assert orch.teardowns


def test_cancel_tears_the_machine_down(app, client, orch):
    job = submit(client)
    orch.status = RunStatus(Phase.RUNNING)
    tick(app)
    assert client.post(f"/v1/jobs/{job['id']}/cancel", headers=AUTH).status_code == 200
    tick(app)
    done = state(client, job["id"])
    assert done["state"] == "cancelled" and orch.alive == set()


def test_a_failed_launch_still_goes_through_teardown(app, client, orch):
    orch.launch_error = RuntimeError("no capacity")
    job = submit(client)
    assert job["state"] == "tearing_down" and "no capacity" in job["reason"]
    tick(app)
    assert state(client, job["id"])["state"] == "failed"
    assert orch.alive == set()


def test_the_node_reports_in_uploads_and_finishes(app, client, orch):
    job = submit(client)
    node = {"Authorization": f"Bearer {run_token(orch)}"}
    base = f"/v1/runs/{job['id']}"

    assert client.post(f"{base}/heartbeat", json={"phase": "run"}, headers=node).json() == {
        "cancel": False
    }
    assert state(client, job["id"])["state"] == "running"
    client.post(f"{base}/host-facts", json={"nvidia_smi_gpus": "A100, 400 W"}, headers=node)

    data = b"telemetry"
    import hashlib

    body = {
        "path": "output/trace.parquet",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    started = client.post(f"{base}/artifacts", json=body, headers=node).json()
    # Not listed, and not completable, until the bytes are really there.
    assert (
        client.post(f"{base}/artifacts/{started['id']}/complete", headers=node).status_code == 409
    )
    assert state(client, job["id"])["artifacts"] == []
    upload = started["upload"]
    assert upload["needs_auth"] is True
    assert client.put(upload["url"], content=data, headers=node).status_code == 200
    assert (
        client.post(f"{base}/artifacts/{started['id']}/complete", headers=node).status_code == 200
    )

    escape = {**body, "path": "../../etc/passwd"}
    assert client.post(f"{base}/artifacts", json=escape, headers=node).status_code == 422

    client.post(f"{base}/finish", json={"exit_code": 0}, headers=node)
    tick(app)
    done = state(client, job["id"])
    assert done["state"] == "succeeded" and done["exit_code"] == 0
    assert done["host_facts"] == {"nvidia_smi_gpus": "A100, 400 W"}
    assert [a["path"] for a in done["artifacts"]] == ["output/trace.parquet"]
    art = done["artifacts"][0]
    content = client.get(f"/v1/jobs/{job['id']}/artifacts/{art['id']}/content", headers=AUTH)
    assert content.content == data
    # The job is over, so the node's token is dead.
    assert client.post(f"{base}/heartbeat", json={}, headers=node).status_code == 401


def test_a_cancelled_job_tells_the_node_to_stop(app, client, orch):
    job = submit(client)
    node = {"Authorization": f"Bearer {run_token(orch)}"}
    client.post(f"/v1/jobs/{job['id']}/cancel", headers=AUTH)
    reply = client.post(f"/v1/runs/{job['id']}/heartbeat", json={}, headers=node).json()
    assert reply == {"cancel": True}
