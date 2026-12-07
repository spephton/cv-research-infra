from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from cvr_api.app import create_app
from cvr_api.config import Settings
from cvr_api.orchestrator import Phase, RunStatus, TaskRequest
from cvr_api.storage import LocalStore
from fastapi.testclient import TestClient

DEV_TOKEN = "dev-token-for-tests"
AUTH = {"Authorization": f"Bearer {DEV_TOKEN}"}
REPO = Path(__file__).resolve().parents[2]

SPEC = {
    "name": "smoke",
    "resources": {"infra": "runpod", "accelerators": "A100-80GB:1"},
    "run": "echo hello",
    "max_runtime": "10m",
}


@dataclass
class ScriptedOrchestrator:
    """Stands in for the machine-renting backend; tests set what it reports."""

    status: RunStatus = field(default_factory=lambda: RunStatus(Phase.LAUNCHING))
    alive: set[str] = field(default_factory=set)
    launched: list[TaskRequest] = field(default_factory=list)
    teardowns: list[str] = field(default_factory=list)
    teardown_works: bool = True
    launch_error: Exception | None = None

    def launch(self, cluster: str, task: TaskRequest) -> str:
        self.alive.add(cluster)
        if self.launch_error:
            raise self.launch_error
        self.launched.append(task)
        return "ref-1"

    def poll(self, cluster: str, launch_ref: str | None) -> RunStatus:
        return self.status

    def teardown(self, cluster: str, launch_ref: str | None = None) -> None:
        self.teardowns.append(cluster)
        if self.teardown_works:
            self.alive.discard(cluster)

    def exists(self, cluster: str, launch_ref: str | None = None) -> bool:
        return cluster in self.alive

    def logs(self, cluster: str, tail: int) -> str:
        return "live log line"


@pytest.fixture
def collector_wheel(tmp_path: Path) -> Path:
    """The collector zipped the way its wheel is: importable straight from the archive."""
    wheel = tmp_path / "cvr_collector-0.0.0-py3-none-any.whl"
    source = REPO / "collector" / "src"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in (source / "cvr_collector").rglob("*.py"):
            archive.write(path, path.relative_to(source).as_posix())
    return wheel


@pytest.fixture
def settings(tmp_path: Path, collector_wheel: Path) -> Settings:
    return Settings(
        database_url="sqlite:///:memory:",
        auto_migrate=True,
        dev_token=DEV_TOKEN,
        run_reconciler=False,
        artifact_dir=tmp_path / "artifacts",
        local_orchestrator_dir=tmp_path / "runs",
        collector_wheel=collector_wheel,
        public_url="http://testserver",
    )


@pytest.fixture
def orch() -> ScriptedOrchestrator:
    return ScriptedOrchestrator()


@pytest.fixture
def app(settings: Settings, orch: ScriptedOrchestrator, tmp_path: Path):
    return create_app(settings, orchestrator=orch, store=LocalStore(settings.artifact_dir))


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


def submit(client: TestClient, **overrides) -> dict:
    response = client.post("/v1/jobs", json={"spec": {**SPEC, **overrides}}, headers=AUTH)
    assert response.status_code == 201, response.text
    return response.json()


def run_token(orch: ScriptedOrchestrator, index: int = -1) -> str:
    return orch.launched[index].secrets["CVR_RUN_TOKEN"]
