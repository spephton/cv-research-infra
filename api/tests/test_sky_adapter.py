"""How SkyPilot's states map onto the platform's.

SkyPilot itself is replaced by a stand-in here, so this checks the adapter's
reading of the SDK, not SkyPilot's behaviour on a real provider.
"""

from __future__ import annotations

import enum
from types import SimpleNamespace

import pytest
from cvr_api.orchestrator import Phase, TaskRequest
from cvr_api.orchestrator.sky import SkyOrchestrator


class ClusterNotUpError(Exception):
    pass


class FakeSky:
    StatusRefreshMode = enum.Enum("StatusRefreshMode", ["NONE", "AUTO", "FORCE"])
    exceptions = SimpleNamespace(ClusterNotUpError=ClusterNotUpError)

    def __init__(self, request="SUCCEEDED", cluster="UP", job="RUNNING", error=None):
        self.request, self.cluster, self.job, self.error = request, cluster, job, error
        self.calls: list[tuple] = []
        self.Task = SimpleNamespace(from_yaml_config=lambda config: config)

    def api_status(self, ids):
        return [SimpleNamespace(status=self.request, status_msg="", error=self.error)]

    def status(self, names, refresh):
        self.calls.append(("status", refresh.name))
        return [SimpleNamespace(status=self.cluster)] if self.cluster else []

    def job_status(self, cluster):
        if self.cluster != "UP":
            raise ClusterNotUpError
        return {1: None, 2: self.job} if self.job else {}

    def get(self, value):
        return value

    def launch(self, task, cluster_name, **kwargs):
        self.calls.append(("launch", task, cluster_name, kwargs))
        return "req-1"

    def down(self, cluster):
        self.calls.append(("down", cluster))

    def api_cancel(self, ids, silent):
        self.calls.append(("api_cancel", ids))


@pytest.mark.parametrize(
    ("request_state", "cluster", "job", "expected"),
    [
        ("RUNNING", None, None, Phase.LAUNCHING),
        ("RUNNING", "INIT", None, Phase.LAUNCHING),
        ("SUCCEEDED", "UP", None, Phase.LAUNCHING),
        ("SUCCEEDED", "UP", "SETTING_UP", Phase.LAUNCHING),
        ("SUCCEEDED", "UP", "RUNNING", Phase.RUNNING),
        ("SUCCEEDED", "UP", "SUCCEEDED", Phase.SUCCEEDED),
        ("SUCCEEDED", "UP", "FAILED_SETUP", Phase.FAILED),
        ("SUCCEEDED", "UP", "CANCELLED", Phase.CANCELLED),
        ("SUCCEEDED", "STOPPED", None, Phase.FAILED),
        ("SUCCEEDED", None, None, Phase.GONE),
        ("FAILED", "INIT", None, Phase.FAILED),
        ("CANCELLED", None, None, Phase.CANCELLED),
    ],
)
def test_poll_maps_skypilot_states(request_state, cluster, job, expected):
    orch = SkyOrchestrator(FakeSky(request_state, cluster, job))
    assert orch.poll("c", "req-1").phase is expected


def test_a_failed_launch_reports_skypilots_reason():
    sky = FakeSky("FAILED", None, None, error={"message": "no A100 available on runpod"})
    assert "no A100 available" in SkyOrchestrator(sky).poll("c", "req-1").detail


def test_launch_passes_the_task_through_and_secrets_stay_secrets():
    sky = FakeSky()
    task = TaskRequest("n", {"infra": "runpod"}, {"A": "1"}, {"CVR_RUN_TOKEN": "t"}, "s", "r")
    assert SkyOrchestrator(sky).launch("c", task) == "req-1"
    _, config, cluster, kwargs = sky.calls[0]
    assert cluster == "c" and kwargs == {}
    assert config["secrets"] == {"CVR_RUN_TOKEN": "t"} and "CVR_RUN_TOKEN" not in config["envs"]


def test_teardown_cancels_a_launch_in_flight_and_exists_asks_the_provider():
    sky = FakeSky(request="RUNNING", cluster=None)
    orch = SkyOrchestrator(sky)
    assert orch.exists("c", "req-1") is True  # the launch could still create a machine
    orch.teardown("c", "req-1")
    assert ("api_cancel", ["req-1"]) in sky.calls and ("down", "c") in sky.calls

    sky.request, sky.calls = "CANCELLED", []
    assert orch.exists("c", "req-1") is False
    assert sky.calls == [("status", "FORCE")]
