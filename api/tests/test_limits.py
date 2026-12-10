"""Spend limits: how many jobs may hold a machine at once."""

from __future__ import annotations

from cvr_api.app import create_app
from cvr_api.auth import PAT_PREFIX, hash_token
from cvr_api.db import AccessToken
from cvr_api.orchestrator import Phase, RunStatus
from cvr_api.storage import LocalStore
from fastapi.testclient import TestClient

from .conftest import AUTH, SPEC, submit


def limited(settings, orch, **limits):
    settings = settings.model_copy(update=limits)
    app = create_app(settings, orchestrator=orch, store=LocalStore(settings.artifact_dir))
    return app, TestClient(app)


def token_for(app, username: str) -> dict[str, str]:
    token = f"{PAT_PREFIX}{username}-test"
    with app.state.sessions.begin() as db:
        db.add(AccessToken(id=username[:8], owner=username, name="t", token_hash=hash_token(token)))
    return {"Authorization": f"Bearer {token}"}


def try_submit(client, headers=AUTH):
    return client.post("/v1/jobs", json={"spec": SPEC}, headers=headers)


def test_a_person_at_their_limit_is_refused_and_nothing_is_launched(settings, orch):
    _, client = limited(settings, orch, max_active_jobs_per_user=2, max_active_jobs=0)
    submit(client)
    submit(client)
    response = try_submit(client)
    assert response.status_code == 429
    assert "2 active jobs" in response.json()["detail"]
    assert len(orch.launched) == 2
    assert len(client.get("/v1/jobs", headers=AUTH).json()["jobs"]) == 2


def test_one_persons_jobs_do_not_use_up_anothers_limit(settings, orch):
    app, client = limited(settings, orch, max_active_jobs_per_user=1, max_active_jobs=0)
    submit(client)
    assert try_submit(client).status_code == 429
    assert try_submit(client, token_for(app, "alice")).status_code == 201


def test_the_platform_wide_limit_counts_everyones_jobs(settings, orch):
    app, client = limited(settings, orch, max_active_jobs_per_user=0, max_active_jobs=2)
    submit(client)
    assert try_submit(client, token_for(app, "alice")).status_code == 201
    response = try_submit(client, token_for(app, "bob"))
    assert response.status_code == 429
    assert "platform already has 2" in response.json()["detail"]


def test_a_job_counts_until_its_machine_is_gone(settings, orch):
    app, client = limited(settings, orch, max_active_jobs_per_user=1, max_active_jobs=0)
    submit(client)
    orch.status = RunStatus(Phase.SUCCEEDED)
    orch.teardown_works = False
    app.state.reconciler.tick()
    # The command has ended but the machine is not confirmed gone, so it may still bill.
    assert try_submit(client).status_code == 429
    orch.alive.clear()  # the provider now reports the machine gone
    app.state.reconciler.tick()
    assert try_submit(client).status_code == 201


def test_zero_means_no_limit(settings, orch):
    _, client = limited(settings, orch, max_active_jobs_per_user=0, max_active_jobs=0)
    for _ in range(12):
        submit(client)
    assert len(orch.launched) == 12
