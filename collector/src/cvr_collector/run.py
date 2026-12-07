"""Wrap a job's command: report in, keep its log, and upload what it wrote.

v1 does not collect telemetry itself. The job's own command does that (Robi
Rahman's launcher writes NVML samples to parquet); this uploads the files and
records the host's limits. Nothing is deleted from the node, and a failed upload
fails the run, so missing data is never silent.
"""

from __future__ import annotations

import hashlib
import os
import platform
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .client import ApiError, Client

UPLOAD_FAILED_EXIT = 97
HOST_FACTS_COMMANDS = {
    # Power and clock limits differ silently between rented hosts and feed the detector.
    "nvidia_smi_power_clock": ["nvidia-smi", "-q", "-d", "POWER,CLOCK"],
    "nvidia_smi_gpus": [
        "nvidia-smi",
        "--query-gpu=index,name,driver_version,memory.total,power.limit,power.default_limit",
        "--format=csv",
    ],
}


def _capture(argv: List[str]) -> Optional[str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def gather_host_facts() -> Dict[str, Any]:
    facts: Dict[str, Any] = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "hostname": platform.node(),
    }
    for name, argv in HOST_FACTS_COMMANDS.items():
        facts[name] = _capture(argv)
    return facts


class Heartbeat(threading.Thread):
    def __init__(self, client: Client, interval: float, on_cancel: Any) -> None:
        super().__init__(daemon=True)
        self.client = client
        self.interval = interval
        self.on_cancel = on_cancel
        self._stop = threading.Event()

    def run(self) -> None:
        while True:
            try:
                reply = self.client.post("heartbeat", {"phase": "run"}, attempts=1)
                if reply and reply.get("cancel"):
                    self.on_cancel()
                    return
            except ApiError as exc:
                print("[cvr] heartbeat failed: %s" % exc, file=sys.stderr)
            if self._stop.wait(self.interval):
                return

    def stop(self) -> None:
        self._stop.set()


def start_command(argv: List[str], cancelled: threading.Event) -> Tuple[Any, Any]:
    """Start the command in its own process group, and return it with a way to stop it."""
    proc = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
    )

    def stop_child() -> None:
        cancelled.set()
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)

    return proc, stop_child


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def upload_file(client: Client, local: Path, remote: str) -> None:
    data = local.read_bytes()
    started = client.post(
        "artifacts",
        {"path": remote, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
    )
    client.upload(started["upload"], data)
    client.post("artifacts/%s/complete" % started["id"], {})


def collect_files(output_dir: Path) -> List[Tuple[Path, str]]:
    if not output_dir.is_dir():
        return []
    files = sorted(p for p in output_dir.rglob("*") if p.is_file())
    return [(p, "output/" + p.relative_to(output_dir).as_posix()) for p in files]


def main_run(argv: List[str]) -> int:
    client = Client.from_env()
    state_dir = Path(os.environ.get("CVR_STATE_DIR", str(Path.home() / ".cvr")))
    state_dir.mkdir(parents=True, exist_ok=True)
    output_dir = Path(os.environ.get("CVR_OUTPUT_DIR", "cvr-output")).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    extras: List[Tuple[Path, str]] = []

    if os.environ.get("CVR_HOST_FACTS", "1") == "1":
        facts = gather_host_facts()
        try:
            client.post("host-facts", facts)
        except ApiError as exc:
            print("[cvr] could not report host facts: %s" % exc, file=sys.stderr)
        text = facts.get("nvidia_smi_power_clock")
        if text:
            facts_file = state_dir / "nvidia-smi-power-clock.txt"
            facts_file.write_text(text)
            extras.append((facts_file, "host/nvidia-smi-power-clock.txt"))

    log_path = state_dir / "run.log"
    cancelled = threading.Event()
    proc, stop_child = start_command(argv, cancelled)
    beat = Heartbeat(client, float(os.environ.get("CVR_HEARTBEAT_SECONDS", "30")), stop_child)
    beat.start()
    with log_path.open("wb") as log:
        assert proc.stdout is not None
        for line in iter(proc.stdout.readline, b""):
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            log.write(line)
            log.flush()
    exit_code = proc.wait()
    beat.stop()
    print("[cvr] command ended with exit code %s" % exit_code, flush=True)

    failures: List[str] = []
    files = [*collect_files(output_dir), *extras, (log_path, "logs/run.log")]
    for local, remote in files:
        try:
            upload_file(client, local, remote)
            print("[cvr] uploaded %s" % remote, flush=True)
        except (ApiError, OSError) as exc:
            failures.append("%s: %s" % (remote, exc))
            print("[cvr] upload failed for %s: %s" % (remote, exc), file=sys.stderr)

    message = ""
    if failures:
        message = "%d of %d uploads failed: %s" % (len(failures), len(files), "; ".join(failures))
        if exit_code == 0:
            exit_code = UPLOAD_FAILED_EXIT
    elif cancelled.is_set():
        message = "stopped on a cancel request"
    try:
        client.post("finish", {"exit_code": exit_code, "message": message[:2000]})
    except ApiError as exc:
        print("[cvr] could not report the end of the run: %s" % exc, file=sys.stderr)
        return exit_code or 1
    return exit_code
