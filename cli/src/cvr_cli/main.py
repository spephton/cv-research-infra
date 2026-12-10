"""cvr: submit and follow research jobs.

Every command takes --json for machine-readable output, so agents can drive it.
Sign in with `cvr login`, or set CVR_API_URL and CVR_TOKEN for headless use.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
import yaml

from . import config
from .login import LoginError, browser_login, refresh

app = typer.Typer(help=__doc__, no_args_is_help=True, add_completion=False)
token_app = typer.Typer(
    help="Access tokens for agents and headless machines.", no_args_is_help=True
)
app.add_typer(token_app, name="token")

FINAL = ("succeeded", "failed", "cancelled")
EXIT_FOR_STATE = {"succeeded": 0, "failed": 1, "cancelled": 2}
JsonFlag = Annotated[bool, typer.Option("--json", help="Print JSON instead of text.")]


def fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


def emit(data: Any, as_json: bool, text: str) -> None:
    typer.echo(json.dumps(data, indent=2) if as_json else text)


class Api:
    def __init__(self) -> None:
        self.creds = config.load()
        self.url = (os.environ.get("CVR_API_URL") or self.creds.api_url).rstrip("/")
        if not self.url:
            raise fail("no API address: run `cvr login --api-url URL` or set CVR_API_URL")
        self.http = httpx.Client(base_url=self.url, timeout=60)

    def _bearer(self) -> str:
        env = os.environ.get("CVR_TOKEN")
        if env:
            return env
        if self.creds.token:
            return self.creds.token
        if not self.creds.access_token:
            raise fail("not signed in: run `cvr login`, or set CVR_TOKEN")
        if self.creds.expired:
            try:
                config.save(refresh(self.creds))
            except LoginError as exc:
                raise fail(str(exc)) from exc
        return self.creds.access_token

    def request(self, method: str, path: str, auth: bool = True, **kwargs: Any) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._bearer()}"} if auth else {}
        try:
            response = self.http.request(method, path, headers=headers, **kwargs)
        except httpx.TransportError as exc:
            raise fail(f"could not reach {self.url}: {exc}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text[:300]
            raise fail(f"{response.status_code}: {detail}")
        return response

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs).json()


def job_line(job: dict[str, Any]) -> str:
    flag = "  ! " + job["attention"] if job.get("attention") else ""
    where = job.get("infra") or "-"
    return (
        f"{job['id']}  {job['state']:<13} {job['name']:<24} {where:<10} {job['created_at']}{flag}"
    )


def job_text(job: dict[str, Any]) -> str:
    lines = [job_line(job)]
    if job.get("reason"):
        lines.append(f"  reason: {job['reason']}")
    if job.get("exit_code") is not None:
        lines.append(f"  exit code: {job['exit_code']}")
    for event in job.get("events", []):
        lines.append(f"  {event['at']}  {event['kind']}  {event['message']}".rstrip())
    for art in job.get("artifacts", []):
        lines.append(f"  file  {art['path']}  ({art['size']} bytes)")
    return "\n".join(lines)


def wait_for(api: Api, job_id: str, quiet: bool, poll: float = 5.0) -> dict[str, Any]:
    last = None
    while True:
        job = api.get(f"/v1/jobs/{job_id}")
        if job["state"] != last and not quiet:
            typer.echo(f"{job_id}: {job['state']}", err=True)
        last = job["state"]
        if last in FINAL:
            return job
        time.sleep(poll)


@app.command()
def login(
    api_url: Annotated[str | None, typer.Option(help="Address of the platform API.")] = None,
    token: Annotated[str | None, typer.Option(help="Use an access token, no browser.")] = None,
    no_browser: Annotated[
        bool, typer.Option(help="Print the sign-in link, don't open it.")
    ] = False,
) -> None:
    """Sign in through the browser, or store an access token."""
    creds = config.load()
    creds.api_url = (api_url or os.environ.get("CVR_API_URL") or creds.api_url).rstrip("/")
    if not creds.api_url:
        raise fail("give the API address once with --api-url")
    if token:
        creds.token, creds.access_token, creds.refresh_token = token, "", ""
    else:
        try:
            info = httpx.get(f"{creds.api_url}/v1/auth/config", timeout=30).json()
        except (httpx.TransportError, ValueError) as exc:
            raise fail(f"could not reach {creds.api_url}: {exc}") from exc
        if info.get("mode") != "cognito":
            raise fail("this deployment has no browser sign-in; use --token")

        def opener(url: str) -> None:
            typer.echo(f"Sign in here:\n  {url}", err=True)
            if not no_browser:
                import webbrowser

                webbrowser.open(url)

        try:
            creds = browser_login(creds, info["domain"], info["client_id"], opener=opener)
        except LoginError as exc:
            raise fail(str(exc)) from exc
    config.save(creds)
    who = Api().get("/v1/me")
    typer.echo(f"signed in to {creds.api_url} as {who['user']}")


@app.command()
def logout() -> None:
    """Forget the stored sign-in. The API address is kept."""
    config.save(config.Credentials(api_url=config.load().api_url))
    typer.echo("signed out")


@app.command()
def whoami(as_json: JsonFlag = False) -> None:
    """Show who the platform thinks you are."""
    api = Api()
    who = api.get("/v1/me")
    role = ", admin" if who.get("admin") else ""
    text = f"{who['user']} (via {who['via']}{role}) at {api.url}"
    emit({**who, "api_url": api.url}, as_json, text)


@app.command()
def submit(
    file: Annotated[Path, typer.Argument(help="Job declaration (YAML).")],
    wait: Annotated[bool, typer.Option(help="Wait for the job to end.")] = False,
    as_json: JsonFlag = False,
) -> None:
    """Submit a job. With --wait, the exit code says how it ended."""
    try:
        text = file.read_text()
        yaml.safe_load(text)
    except OSError as exc:
        raise fail(f"cannot read {file}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise fail(f"{file} is not valid YAML: {exc}") from exc
    api = Api()
    job = api.request("POST", "/v1/jobs", json={"yaml": text}).json()
    if wait:
        job = wait_for(api, job["id"], quiet=as_json)
    emit(job, as_json, job_text(job) if wait else f"submitted {job['id']}")
    if wait:
        raise typer.Exit(EXIT_FOR_STATE[job["state"]])


@app.command("list")
def list_jobs(
    active: Annotated[bool, typer.Option(help="Only jobs that have not ended.")] = False,
    mine: Annotated[bool, typer.Option(help="Only my jobs.")] = False,
    limit: int = 50,
    as_json: JsonFlag = False,
) -> None:
    """List jobs, newest first. Jobs needing attention are marked with '!'."""
    params: dict[str, Any] = {"limit": limit, "mine": mine}
    if active:
        params["state"] = "active"
    jobs = Api().get("/v1/jobs", params=params)["jobs"]
    emit(jobs, as_json, "\n".join(job_line(j) for j in jobs) or "no jobs")


@app.command()
def status(job_id: str, as_json: JsonFlag = False) -> None:
    """Show one job: state, timeline and stored files."""
    job = Api().get(f"/v1/jobs/{job_id}")
    emit(job, as_json, job_text(job))


@app.command()
def wait(job_id: str, as_json: JsonFlag = False) -> None:
    """Wait for a job to end. The exit code says how it ended."""
    job = wait_for(Api(), job_id, quiet=as_json)
    emit(job, as_json, job_text(job))
    raise typer.Exit(EXIT_FOR_STATE[job["state"]])


@app.command()
def logs(
    job_id: str, tail: Annotated[int, typer.Option(help="Lines from the end; 0 for all.")] = 200
) -> None:
    """Print a job's output: live while it runs, from storage afterwards."""
    typer.echo(Api().request("GET", f"/v1/jobs/{job_id}/logs", params={"tail": tail}).text)


@app.command()
def cancel(job_id: str, as_json: JsonFlag = False) -> None:
    """Stop a job and destroy its machine."""
    job = Api().request("POST", f"/v1/jobs/{job_id}/cancel").json()
    emit(job, as_json, f"cancel requested for {job_id} (state: {job['state']})")


@app.command()
def download(
    job_id: str,
    dest: Annotated[Path, typer.Option("--dir", help="Where to put the files.")] = Path("."),
    as_json: JsonFlag = False,
) -> None:
    """Download everything a job stored, into DIR/<job id>/."""
    api = Api()
    job = api.get(f"/v1/jobs/{job_id}")
    saved = []
    for art in job["artifacts"]:
        link = api.get(f"/v1/jobs/{job_id}/artifacts/{art['id']}")
        if link["needs_auth"]:
            data = api.request("GET", link["url"].removeprefix(api.url)).content
        else:
            data = httpx.get(link["url"], timeout=300).raise_for_status().content
        target = dest / job_id / art["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        saved.append(str(target))
    emit(saved, as_json, "\n".join(saved) or "this job stored no files")


@token_app.command("create")
def token_create(name: str, days: int = 90, as_json: JsonFlag = False) -> None:
    """Make an access token. It is shown once; needs a browser sign-in."""
    made = Api().request("POST", "/v1/tokens", json={"name": name, "expires_days": days}).json()
    emit(made, as_json, f"{made['token']}\n(expires {made['expires_at']}; shown only now)")


@token_app.command("list")
def token_list(as_json: JsonFlag = False) -> None:
    """List my access tokens."""
    rows = Api().get("/v1/tokens")["tokens"]
    text = "\n".join(
        f"{r['id']}  {r['name']:<20} expires {r['expires_at']}{'  revoked' if r['revoked'] else ''}"
        for r in rows
    )
    emit(rows, as_json, text or "no tokens")


@token_app.command("revoke")
def token_revoke(token_id: str) -> None:
    """Revoke an access token."""
    Api().request("DELETE", f"/v1/tokens/{token_id}")
    typer.echo(f"revoked {token_id}")


if __name__ == "__main__":
    sys.exit(app())
