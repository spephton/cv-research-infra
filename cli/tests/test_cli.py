"""The tool against a real API process, with a subprocess standing in for the machine."""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading
import time
import typing
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from cvr_api.app import create_app
from cvr_api.config import Settings
from cvr_cli import config, login
from cvr_cli.main import app
from typer.testing import CliRunner

REPO = Path(__file__).resolve().parents[2]
DEV_TOKEN = "dev-token-for-tests"
runner = CliRunner()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def api_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    wheel = tmp_path / "cvr_collector-0.0.0-py3-none-any.whl"
    source = REPO / "collector" / "src"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path in (source / "cvr_collector").rglob("*.py"):
            archive.write(path, path.relative_to(source).as_posix())
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'cli.db'}",
        auto_migrate=True,
        dev_token=DEV_TOKEN,
        orchestrator="local",
        reconcile_interval_seconds=0.2,
        artifact_dir=tmp_path / "artifacts",
        local_orchestrator_dir=tmp_path / "runs",
        collector_wheel=wheel,
        public_url=url,
    )
    server = uvicorn.Server(uvicorn.Config(create_app(settings), port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        try:
            httpx.get(f"{url}/healthz")
            break
        except httpx.TransportError:
            time.sleep(0.05)
    monkeypatch.setenv("CVR_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("CVR_TOKEN", raising=False)
    monkeypatch.delenv("CVR_API_URL", raising=False)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def run(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output


def test_commands_refuse_to_run_before_sign_in(api_url):
    assert "no API address" in run("list", code=1)
    run("login", "--api-url", api_url, "--token", "wrong", code=1)


def test_submit_wait_logs_and_download(api_url, tmp_path):
    assert "signed in" in run("login", "--api-url", api_url, "--token", DEV_TOKEN)
    mode = (tmp_path / "config" / "credentials.json").stat().st_mode & 0o777
    assert mode == 0o600

    spec = tmp_path / "job.yaml"
    spec.write_text(
        "name: cli-job\n"
        "run: mkdir -p cvr-output && echo measured | tee cvr-output/trace.txt\n"
        "collect: {host_facts: false}\n"
        "max_runtime: 1m\n"
    )
    job = json.loads(run("submit", str(spec), "--wait", "--json"))
    assert job["state"] == "succeeded"

    listed = json.loads(run("list", "--json"))
    assert [j["id"] for j in listed] == [job["id"]]
    assert "measured" in run("logs", job["id"])
    saved = json.loads(run("download", job["id"], "--dir", str(tmp_path / "dl"), "--json"))
    assert (tmp_path / "dl" / job["id"] / "output" / "trace.txt").read_text() == "measured\n"
    assert len(saved) == 2


def test_a_failed_job_gives_a_nonzero_exit_and_says_why(api_url, tmp_path):
    run("login", "--api-url", api_url, "--token", DEV_TOKEN)
    spec = tmp_path / "bad.yaml"
    spec.write_text("name: cli-bad\nrun: exit 4\ncollect: {host_facts: false}\nmax_runtime: 1m\n")
    output = run("submit", str(spec), "--wait", code=1)
    assert "failed" in output and "exit code: 4" in output

    spec.write_text("name: cli-bad\nrun: echo\nresources: {infra: gcp}\n")
    assert "not enabled" in run("submit", str(spec), code=1)


def test_an_access_token_made_by_the_tool_signs_in(api_url):
    run("login", "--api-url", api_url, "--token", DEV_TOKEN)
    made = json.loads(run("token", "create", "agent", "--json"))
    run("login", "--token", made["token"])
    assert "dev (via token)" in run("whoami")
    run("logout")
    assert "not signed in" in run("whoami", code=1)


class FakeSignIn(BaseHTTPRequestHandler):
    """A stand-in for the hosted sign-in page that enforces the PKCE check."""

    challenges: typing.ClassVar[dict[str, str]] = {}

    def do_GET(self) -> None:
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        type(self).challenges["code-123"] = query["code_challenge"]
        target = f"{query['redirect_uri']}?code=code-123&state={query['state']}"
        self.send_response(302)
        self.send_header("Location", target)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        ok = type(self).challenges.get(form.get("code", "")) == expected
        body = json.dumps(
            {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600}
            if ok
            else {"error": "invalid_grant"}
        ).encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def test_browser_login_swaps_the_code_using_its_pkce_verifier():
    server = HTTPServer(("127.0.0.1", free_port()), FakeSignIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    domain = f"http://127.0.0.1:{server.server_port}"
    try:
        creds = login.browser_login(
            config.Credentials(),
            domain,
            "client-1",
            opener=lambda url: httpx.get(url, follow_redirects=True),
            timeout=10,
        )
    finally:
        server.shutdown()
    assert (creds.access_token, creds.refresh_token) == ("access-1", "refresh-1")
    assert not creds.expired
