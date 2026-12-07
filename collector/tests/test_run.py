"""The collector against a stand-in API, for the failure paths the end-to-end tests don't reach."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from cvr_collector.__main__ import main


class StandInApi(BaseHTTPRequestHandler):
    calls: list = []  # noqa: RUF012
    refuse_uploads_for = ""

    def _reply(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        kind = self.path.rsplit("/", 1)[-1]
        type(self).calls.append((kind, body))
        if kind == "artifacts":
            url = f"http://127.0.0.1:{self.server.server_port}/blob/{body['path']}"
            self._reply(201, {"id": 1, "upload": {"url": url, "method": "PUT", "headers": {}}})
        else:
            self._reply(200, {"cancel": False})

    def do_PUT(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        refused = type(self).refuse_uploads_for
        self._reply(403 if refused and refused in self.path else 200, {})

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    StandInApi.calls, StandInApi.refuse_uploads_for = [], ""
    server = HTTPServer(("127.0.0.1", 0), StandInApi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("CVR_API_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("CVR_JOB_ID", "job-1")
    monkeypatch.setenv("CVR_RUN_TOKEN", "cvr_run_test")
    monkeypatch.setenv("CVR_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CVR_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("CVR_HOST_FACTS", "0")
    monkeypatch.setenv("CVR_HEARTBEAT_SECONDS", "0.2")
    yield StandInApi
    server.shutdown()


def finish_call(api) -> dict:
    return next(body for kind, body in api.calls if kind == "finish")


def test_a_failed_upload_fails_the_run_and_names_the_file(api, tmp_path):
    api.refuse_uploads_for = "trace.parquet"
    script = f"mkdir -p {tmp_path}/out && echo data > {tmp_path}/out/trace.parquet"
    code = main(["run", "--", "bash", "-c", script])
    assert code == 97
    finish = finish_call(api)
    assert finish["exit_code"] == 97
    assert "1 of 2 uploads failed" in finish["message"] and "trace.parquet" in finish["message"]
    # The file is still on the node: nothing was deleted.
    assert (tmp_path / "out" / "trace.parquet").exists()


def test_the_commands_own_exit_code_wins_over_an_upload_failure(api, tmp_path):
    api.refuse_uploads_for = "run.log"
    assert main(["run", "--", "bash", "-c", "exit 5"]) == 5
    assert finish_call(api)["exit_code"] == 5


def test_a_clean_run_uploads_every_file_then_reports_success(api, tmp_path):
    script = (
        f"mkdir -p {tmp_path}/out/a && echo 1 > {tmp_path}/out/a/x && echo 2 > {tmp_path}/out/y"
    )
    assert main(["run", "--", "bash", "-c", script]) == 0
    uploaded = [body["path"] for kind, body in api.calls if kind == "artifacts"]
    assert uploaded == ["output/a/x", "output/y", "logs/run.log"]
    assert finish_call(api) == {"exit_code": 0, "message": ""}
    assert [kind for kind, _ in api.calls][-1] == "finish"


def test_missing_settings_are_reported_not_crashed_on(monkeypatch, capsys):
    monkeypatch.delenv("CVR_RUN_TOKEN", raising=False)
    monkeypatch.delenv("CVR_API_URL", raising=False)
    assert main(["heartbeat"]) == 1
    assert "missing environment variable" in capsys.readouterr().err
