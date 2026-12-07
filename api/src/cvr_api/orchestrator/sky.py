"""SkyPilot behind the Orchestrator interface. The only module that imports `sky`.

The SDK talks to the SkyPilot API server named by SKYPILOT_API_SERVER_ENDPOINT.
Calls return a request ID at once; `sky.get` waits for the result, so this only
waits on quick requests (status reads) and leaves slow ones (launch, down) running
on the server, to be checked on the next poll.

Written against skypilot 0.14.3. No job has yet run to completion on a rented machine.
"""

from __future__ import annotations

import io
import logging
import re
from typing import Any

from .base import Phase, RunStatus, TaskRequest

log = logging.getLogger("cvr.sky")

_JOB_PHASE = {
    "INIT": Phase.LAUNCHING,
    "PENDING": Phase.LAUNCHING,
    "SETTING_UP": Phase.LAUNCHING,
    "RUNNING": Phase.RUNNING,
    "SUCCEEDED": Phase.SUCCEEDED,
    "FAILED": Phase.FAILED,
    "FAILED_SETUP": Phase.FAILED,
    "FAILED_DRIVER": Phase.FAILED,
    "CANCELLED": Phase.CANCELLED,
}
_REQUEST_IN_FLIGHT = ("PENDING", "WAITING", "RUNNING")
# SkyPilot's error messages carry terminal colour codes.
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Settings a provider needs that SkyPilot does not send by itself. They go into each
# task as SkyPilot's `config`, and SkyPilot reads only the provider it launches on.
#
# vast: SkyPilot 0.14.3 does not tell Vast.ai how the machine is to be reached. The
# Vast.ai SDK used to fill in "ssh"; from 1.6.0 it sends nothing, and Vast.ai then
# runs the image as it is, with no SSH server and without the start-up command that
# installs SkyPilot's key. The machine is rented and SkyPilot gives up after trying
# to connect for ten minutes.
_PROVIDER_CONFIG: dict[str, Any] = {"vast": {"create_instance_kwargs": {"runtype": "ssh"}}}


def _name(value: Any) -> str:
    """Enum member or plain string, as its upper-case name."""
    return str(getattr(value, "name", value)).upper()


class SkyOrchestrator:
    def __init__(self, sky_module: Any = None, autodown_minutes: int = 0) -> None:
        if sky_module is None:
            import sky as sky_module
        self.sky = sky_module
        # A second line of defence if this service dies mid-job: the node destroys
        # itself after being idle. Off until tested on each provider.
        self.autodown_minutes = autodown_minutes

    # -- helpers ---------------------------------------------------------------

    def _request_state(self, launch_ref: str | None) -> tuple[str, str]:
        if not launch_ref:
            return "UNKNOWN", ""
        payloads = self.sky.api_status([launch_ref])
        if not payloads:
            return "UNKNOWN", ""
        payload = payloads[0]
        # The payload's `error` is never filled in by api_status (it holds the text
        # "null"); `_launch_error` asks for it separately.
        return _name(payload.status), payload.status_msg or ""

    def _launch_error(self, launch_ref: str) -> str:
        """Why a finished launch failed: asking for its result raises its error."""
        try:
            self.sky.get(launch_ref)
        except Exception as exc:
            return _ANSI.sub("", f"{type(exc).__name__}: {exc}")[:500]
        return ""

    def _cluster(self, cluster: str, force: bool = False) -> Any | None:
        mode = self.sky.StatusRefreshMode.FORCE if force else self.sky.StatusRefreshMode.AUTO
        records = self.sky.get(self.sky.status([cluster], refresh=mode))
        return records[0] if records else None

    # -- Orchestrator ----------------------------------------------------------

    def launch(self, cluster: str, task: TaskRequest) -> str:
        config: dict[str, Any] = {
            "name": task.name,
            "resources": task.resources,
            "envs": task.envs,
            "secrets": task.secrets,
            "setup": task.setup,
            "run": task.run,
            "config": _PROVIDER_CONFIG,
            **task.extra,
        }
        sky_task = self.sky.Task.from_yaml_config(config)
        kwargs: dict[str, Any] = {}
        if self.autodown_minutes:
            kwargs = {"idle_minutes_to_autostop": self.autodown_minutes, "down": True}
        return str(self.sky.launch(sky_task, cluster_name=cluster, **kwargs))

    def poll(self, cluster: str, launch_ref: str | None) -> RunStatus:
        request, detail = self._request_state(launch_ref)
        if request == "FAILED":
            detail = self._launch_error(launch_ref) or detail
            return RunStatus(
                Phase.FAILED, f"launch failed: {detail}" if detail else "launch failed"
            )
        if request == "CANCELLED":
            return RunStatus(Phase.CANCELLED, "launch was cancelled")

        record = self._cluster(cluster)
        if record is None:
            if request in _REQUEST_IN_FLIGHT:
                return RunStatus(Phase.LAUNCHING, "waiting for a machine")
            return RunStatus(Phase.GONE, "the machine no longer exists")

        status = _name(record.status)
        if status != "UP":
            if request in _REQUEST_IN_FLIGHT:
                return RunStatus(Phase.LAUNCHING, f"machine is {status.lower()}")
            return RunStatus(Phase.FAILED, f"machine is {status.lower()}, not up")

        try:
            jobs = self.sky.get(self.sky.job_status(cluster))
        except self.sky.exceptions.ClusterNotUpError:
            return RunStatus(Phase.LAUNCHING, "machine is starting")
        known = {job_id: state for job_id, state in jobs.items() if state is not None}
        if not known:
            return RunStatus(Phase.LAUNCHING, "machine is up; the job has not started")
        latest = known[max(known, key=lambda job_id: job_id or 0)]
        phase = _JOB_PHASE.get(_name(latest), Phase.FAILED)
        return RunStatus(phase, f"job is {_name(latest).lower()}")

    def teardown(self, cluster: str, launch_ref: str | None = None) -> None:
        request, _ = self._request_state(launch_ref)
        if request in _REQUEST_IN_FLIGHT:
            # Otherwise the launch could finish after the down and leave a machine.
            self.sky.api_cancel([launch_ref], silent=True)
        self.sky.down(cluster)

    def exists(self, cluster: str, launch_ref: str | None = None) -> bool:
        request, _ = self._request_state(launch_ref)
        if request in _REQUEST_IN_FLIGHT:
            return True
        # FORCE asks the provider, so this reflects what is really there, not a cache.
        return self._cluster(cluster, force=True) is not None

    def logs(self, cluster: str, tail: int) -> str:
        buffer = io.StringIO()
        self.sky.tail_logs(cluster, None, follow=False, tail=tail, output_stream=buffer)
        return buffer.getvalue()
