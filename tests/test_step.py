"""Behaviour tests for tools/step.sh, the step recorder used for run transcripts."""

import os
import signal
import subprocess
import time
from pathlib import Path

STEP = Path(__file__).resolve().parents[1] / "tools" / "step.sh"


def run_step(log_dir, name, *cmd):
    return subprocess.run([str(STEP), str(log_dir), name, "--", *cmd],
                          capture_output=True, text=True)


def test_success_writes_header_output_footer(tmp_path):
    result = run_step(tmp_path, "hello", "echo", "hello")
    assert result.returncode == 0
    assert "hello" in result.stdout  # still shown live, not only logged
    log = (tmp_path / "01-hello.log").read_text()
    assert "# step: hello" in log
    assert "# start_utc: " in log
    assert "\nhello\n" in log
    assert "# exit: 0" in log


def test_failure_propagates_exit_code_and_logs_stderr(tmp_path):
    result = run_step(tmp_path, "fails", "sh", "-c", "echo oops >&2; exit 3")
    assert result.returncode == 3
    log = (tmp_path / "01-fails.log").read_text()
    assert "oops" in log
    assert "# exit: 3" in log


def test_interrupted_step_still_writes_footer(tmp_path):
    # A tool timeout or Ctrl-C signals the whole process group mid-command.
    proc = subprocess.Popen([str(STEP), str(tmp_path), "slow", "--", "sleep", "30"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
    log = tmp_path / "01-slow.log"
    deadline = time.time() + 5
    while not (log.exists() and "# cmd:" in log.read_text()) and time.time() < deadline:
        time.sleep(0.05)
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(timeout=10)
    text = log.read_text()
    assert "# end_utc: " in text
    assert "# exit: 143" in text
    assert proc.returncode == 143


def test_rerun_same_name_does_not_overwrite(tmp_path):
    run_step(tmp_path, "x", "echo", "first")
    run_step(tmp_path, "x", "echo", "second")
    assert "first" in (tmp_path / "01-x.log").read_text()
    assert "second" in (tmp_path / "02-x.log").read_text()
