"""The seam between the platform and whatever rents machines.

Nothing outside this package knows SkyPilot exists. The reconciler drives jobs
through this interface, so a second backend, or a patched SkyPilot, slots in here.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Protocol


class Phase(str, enum.Enum):
    LAUNCHING = "launching"  # renting, booting or running setup
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    GONE = "gone"  # no machine and no launch in flight


@dataclass(frozen=True)
class RunStatus:
    phase: Phase
    detail: str = ""


@dataclass
class TaskRequest:
    """A fully prepared task: the user's declaration plus the platform's wrapping."""

    name: str
    resources: dict[str, Any]
    envs: dict[str, str]
    secrets: dict[str, str]
    setup: str
    run: str
    extra: dict[str, Any] = field(default_factory=dict)


class Orchestrator(Protocol):
    def launch(self, cluster: str, task: TaskRequest) -> str:
        """Start renting a machine and running the task. Returns a reference for `poll`."""
        ...

    def poll(self, cluster: str, launch_ref: str | None) -> RunStatus: ...

    def teardown(self, cluster: str, launch_ref: str | None = None) -> None:
        """Ask for the machine, and any launch still in flight, to be destroyed.

        Safe to call repeatedly.
        """
        ...

    def exists(self, cluster: str, launch_ref: str | None = None) -> bool:
        """Whether the machine, or any trace of it that could cost money, still exists."""
        ...

    def logs(self, cluster: str, tail: int) -> str: ...
