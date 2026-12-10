from __future__ import annotations

import pytest

from .conftest import AUTH, SPEC, run_token, submit


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"resources": {"infra": "aws"}}, "not enabled"),
        ({"resources": {"infra": "runpod", "autostop": True}}, "resources.autostop"),
        ({"file_mounts": {"/data": "s3://x"}}, "file_mounts"),
        ({"envs": {"CVR_RUN_TOKEN": "x"}}, "reserved prefix"),
        ({"max_runtime": "soon"}, "must look like"),
        ({"max_runtime": "48h"}, "at most 24h"),
        ({"name": "Has Spaces"}, "name"),
        ({"run": ""}, "run"),
    ],
)
def test_bad_declarations_are_refused_with_the_reason(client, orch, change, expected):
    response = client.post("/v1/jobs", json={"spec": {**SPEC, **change}}, headers=AUTH)
    assert response.status_code == 422
    assert expected in response.json()["detail"]
    assert orch.launched == []


def test_yaml_text_is_accepted(client, orch):
    text = "name: from-yaml\nresources: {infra: vast/us}\nrun: echo hi\n"
    response = client.post("/v1/jobs", json={"yaml": text}, headers=AUTH)
    assert response.status_code == 201
    assert orch.launched[0].resources == {"infra": "vast/us"}


def test_the_task_wraps_the_users_command_and_carries_a_run_token(client, orch):
    job = submit(client, envs={"SEED": "7"}, setup="pip list")
    task = orch.launched[0]
    assert task.envs["SEED"] == "7"
    assert task.envs["CVR_JOB_ID"] == job["id"]
    assert task.secrets["CVR_RUN_TOKEN"].startswith("cvr_run_")
    assert "pip list" in task.setup
    assert "echo hello" in task.run and "cvr_collector run" in task.run
    # The token is never stored or shown: only the node gets it.
    assert (
        task.secrets["CVR_RUN_TOKEN"] not in client.get(f"/v1/jobs/{job['id']}", headers=AUTH).text
    )


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "x"}])
def test_requests_without_a_valid_sign_in_get_nothing(client, header):
    for path in ("/v1/jobs", "/v1/me", "/v1/tokens", "/v1/collector/wheel"):
        assert client.get(path, headers=header).status_code == 401


def test_access_tokens_work_until_revoked_and_cannot_mint_more(client):
    made = client.post("/v1/tokens", json={"name": "agent"}, headers=AUTH).json()
    pat = {"Authorization": f"Bearer {made['token']}"}
    assert client.get("/v1/me", headers=pat).json() == {
        "user": "dev",
        "via": "token",
        "admin": False,
    }
    assert client.post("/v1/tokens", json={"name": "more"}, headers=pat).status_code == 403
    listed = client.get("/v1/tokens", headers=AUTH).json()["tokens"]
    assert [t["name"] for t in listed] == ["agent"] and "token" not in listed[0]
    assert client.delete(f"/v1/tokens/{made['id']}", headers=AUTH).status_code == 200
    assert client.get("/v1/me", headers=pat).status_code == 401


def test_a_run_token_only_reaches_its_own_run(client, orch):
    first, second = submit(client), submit(client, name="other")
    token = {"Authorization": f"Bearer {run_token(orch, 0)}"}
    assert (
        client.post(f"/v1/runs/{first['id']}/heartbeat", json={}, headers=token).status_code == 200
    )
    assert (
        client.post(f"/v1/runs/{second['id']}/heartbeat", json={}, headers=token).status_code == 403
    )
    assert client.get("/v1/jobs", headers=token).status_code == 403
    assert client.post("/v1/jobs", json={"spec": SPEC}, headers=token).status_code == 403
    assert client.get("/v1/collector/wheel", headers=token).status_code == 200
