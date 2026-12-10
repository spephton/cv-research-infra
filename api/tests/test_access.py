"""Who may act on whose jobs: owners on their own, admins on anyone's."""

from __future__ import annotations

import pytest
from cvr_api.app import create_app
from cvr_api.auth import PAT_PREFIX, hash_token
from cvr_api.db import AccessToken
from cvr_api.storage import LocalStore
from fastapi.testclient import TestClient

from .conftest import AUTH, submit


def token_for(app, username: str) -> dict[str, str]:
    """An access token for another person, made the way the API stores one."""
    token = f"{PAT_PREFIX}{username}-test"
    with app.state.sessions.begin() as db:
        db.add(
            AccessToken(id=username[:8], owner=username, name="test", token_hash=hash_token(token))
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_app(settings, orch):
    settings = settings.model_copy(update={"admins": " boss , other-admin"})
    return create_app(settings, orchestrator=orch, store=LocalStore(settings.artifact_dir))


def test_someone_else_cannot_cancel_your_job(app, client, orch):
    job = submit(client)
    mallory = token_for(app, "mallory")
    response = client.post(f"/v1/jobs/{job['id']}/cancel", headers=mallory)
    assert response.status_code == 403
    assert "belongs to dev" in response.json()["detail"]
    after = client.get(f"/v1/jobs/{job['id']}", headers=AUTH).json()
    assert after["cancel_requested"] is False
    assert not any(e["kind"] == "cancel_requested" for e in after["events"])


def test_the_owner_can_cancel_their_own_job(client):
    job = submit(client)
    response = client.post(f"/v1/jobs/{job['id']}/cancel", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["cancel_requested"] is True


def test_an_admin_can_cancel_anyones_job_and_it_is_recorded(admin_app):
    client = TestClient(admin_app)
    job = submit(client)
    boss = token_for(admin_app, "boss")
    response = client.post(f"/v1/jobs/{job['id']}/cancel", headers=boss)
    assert response.status_code == 200
    assert response.json()["cancel_requested"] is True
    messages = [e["message"] for e in response.json()["events"] if e["kind"] == "cancel_requested"]
    assert messages == ["by boss (admin)"]


def test_everyone_signed_in_can_still_read_every_job(app, client):
    job = submit(client)
    mallory = token_for(app, "mallory")
    assert client.get(f"/v1/jobs/{job['id']}", headers=mallory).status_code == 200
    listed = client.get("/v1/jobs", headers=mallory).json()["jobs"]
    assert [j["id"] for j in listed] == [job["id"]]


def test_me_says_whether_you_are_an_admin(admin_app):
    client = TestClient(admin_app)
    assert client.get("/v1/me", headers=AUTH).json()["admin"] is False
    boss = token_for(admin_app, "boss")
    assert client.get("/v1/me", headers=boss).json() == {
        "user": "boss",
        "via": "token",
        "admin": True,
    }
