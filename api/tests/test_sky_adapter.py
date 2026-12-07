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


class NoCloudAccessError(Exception):
    pass


class FakeSky:
    StatusRefreshMode = enum.Enum("StatusRefreshMode", ["NONE", "AUTO", "FORCE"])
    exceptions = SimpleNamespace(ClusterNotUpError=ClusterNotUpError)

    def __init__(self, request="SUCCEEDED", cluster="UP", job="RUNNING", failure=None):
        self.request, self.cluster, self.job, self.failure = request, cluster, job, failure
        self.calls: list[tuple] = []
        self.Task = SimpleNamespace(from_yaml_config=lambda config: config)

    def api_status(self, ids):
        # As SkyPilot 0.14.3's server sends it: the error is never included, and the
        # field holds the JSON text "null" (`Request.readable_encode`).
        return [SimpleNamespace(status=self.request, status_msg=None, error="null")]

    def status(self, names, refresh):
        self.calls.append(("status", refresh.name))
        return [SimpleNamespace(status=self.cluster)] if self.cluster else []

    def job_status(self, cluster):
        if self.cluster != "UP":
            raise ClusterNotUpError
        return {1: None, 2: self.job} if self.job else {}

    def get(self, value):
        # Asking for a failed request's result raises the error the request failed with.
        if value == "req-1" and self.request == "FAILED" and self.failure:
            raise self.failure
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
    # The message SkyPilot gave when no provider key was set (2026-12-07), colour codes included.
    failure = NoCloudAccessError("Cloud access is not set up. Run: \x1b[1msky check\x1b[0m")
    status = SkyOrchestrator(FakeSky("FAILED", None, None, failure=failure)).poll("c", "req-1")
    assert status.phase is Phase.FAILED
    assert status.detail == (
        "launch failed: NoCloudAccessError: Cloud access is not set up. Run: sky check"
    )


def test_launch_passes_the_task_through_and_secrets_stay_secrets():
    sky = FakeSky()
    task = TaskRequest("n", {"infra": "runpod"}, {"A": "1"}, {"CVR_RUN_TOKEN": "t"}, "s", "r")
    assert SkyOrchestrator(sky).launch("c", task) == "req-1"
    _, config, cluster, kwargs = sky.calls[0]
    assert cluster == "c" and kwargs == {}
    assert config["secrets"] == {"CVR_RUN_TOKEN": "t"} and "CVR_RUN_TOKEN" not in config["envs"]


def test_launch_asks_vast_for_a_machine_with_ssh():
    # Without this the Vast.ai SDK (1.6.0 and later) sends no run type, Vast.ai starts
    # the machine with no SSH server, and SkyPilot times out trying to connect
    # (job-bfbb5f56c3, 2026-12-07).
    sky = FakeSky()
    SkyOrchestrator(sky).launch("c", TaskRequest("n", {"infra": "vast"}, {}, {}, None, "r"))
    sent = sky.calls[0][1]
    assert sent["config"]["vast"]["create_instance_kwargs"] == {"runtype": "ssh"}


def test_teardown_cancels_a_launch_in_flight_and_exists_asks_the_provider():
    sky = FakeSky(request="RUNNING", cluster=None)
    orch = SkyOrchestrator(sky)
    assert orch.exists("c", "req-1") is True  # the launch could still create a machine
    orch.teardown("c", "req-1")
    assert ("api_cancel", ["req-1"]) in sky.calls and ("down", "c") in sky.calls

    sky.request, sky.calls = "CANCELLED", []
    assert orch.exists("c", "req-1") is False
    assert sky.calls == [("status", "FORCE")]
