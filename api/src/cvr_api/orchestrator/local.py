"""Runs a job as a subprocess on this machine. For development and tests; rents nothing."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
from pathlib import Path

from .base import Phase, RunStatus, TaskRequest


class LocalOrchestrator:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._procs: dict[str, subprocess.Popen[bytes]] = {}

    def _dir(self, cluster: str) -> Path:
        return self.root / cluster

    def launch(self, cluster: str, task: TaskRequest) -> str:
        home = self._dir(cluster)
        (home / "workdir").mkdir(parents=True, exist_ok=True)
        script = home / "task.sh"
        script.write_text(f"set -e\n{task.setup}\n{task.run}\n")
        env = {**os.environ, **task.envs, **task.secrets, "HOME": str(home)}
        with (home / "task.log").open("wb") as log:
            proc = subprocess.Popen(
                ["bash", str(script)],
                cwd=home / "workdir",
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self._procs[cluster] = proc
        return str(proc.pid)

    def poll(self, cluster: str, launch_ref: str | None) -> RunStatus:
        proc = self._procs.get(cluster)
        if proc is None:
            return RunStatus(Phase.GONE, "no local process for this job (the API restarted?)")
        code = proc.poll()
        if code is None:
            return RunStatus(Phase.RUNNING)
        if code == 0:
            return RunStatus(Phase.SUCCEEDED)
        return RunStatus(Phase.FAILED, f"exit code {code}")

    def teardown(self, cluster: str, launch_ref: str | None = None) -> None:
        proc = self._procs.pop(cluster, None)
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
        shutil.rmtree(self._dir(cluster), ignore_errors=True)

    def exists(self, cluster: str, launch_ref: str | None = None) -> bool:
        return cluster in self._procs or self._dir(cluster).exists()

    def logs(self, cluster: str, tail: int) -> str:
        log = self._dir(cluster) / "task.log"
        if not log.is_file():
            return ""
        lines = log.read_text(errors="replace").splitlines()
        return "\n".join(lines[-tail:] if tail else lines)
