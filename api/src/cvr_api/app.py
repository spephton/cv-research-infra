# No "from __future__ import annotations" here: FastAPI must see the real types of the
# dependency aliases defined inside create_app.
import datetime as dt
import logging
import secrets
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import yaml
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import migrate
from .auth import PAT_PREFIX, RUN_PREFIX, Authenticator, AuthError, Principal, hash_token, new_token
from .config import Settings, get_settings
from .db import AccessToken, Artifact, Job, as_utc, make_engine, make_session_factory, utcnow
from .orchestrator import Orchestrator
from .reconciler import FINAL_STATES, Reconciler, add_event, begin_teardown, mark_running
from .spec import SpecError, validate_spec
from .storage import ArtifactStore, LocalStore, S3Store, safe_relative_path
from .tasks import build_task

log = logging.getLogger("cvr.api")

HEARTBEAT_STALE_SECONDS = 300
TEARDOWN_SLOW_SECONDS = 600
RUN_LOG_PATH = "logs/run.log"


def make_orchestrator(settings: Settings) -> Orchestrator:
    if settings.orchestrator == "sky":
        from .orchestrator.sky import SkyOrchestrator

        return SkyOrchestrator(autodown_minutes=settings.sky_autodown_minutes)
    if settings.orchestrator == "local":
        from .orchestrator.local import LocalOrchestrator

        return LocalOrchestrator(settings.local_orchestrator_dir)
    raise ValueError(f"unknown CVR_ORCHESTRATOR {settings.orchestrator!r}")


def make_store(settings: Settings) -> ArtifactStore:
    if settings.artifact_bucket:
        return S3Store(settings.artifact_bucket, settings.s3_endpoint_url)
    return LocalStore(settings.artifact_dir)


def iso(value: dt.datetime | None) -> str | None:
    value = as_utc(value)
    return value.isoformat(timespec="seconds") if value else None


def attention(job: Job, settings: Settings) -> str | None:
    """Why a person should look at this job, if they should. Drives the 'stuck' view."""
    now = utcnow()
    if job.state == "tearing_down":
        started = as_utc(job.teardown_started_at)
        if started and (now - started).total_seconds() > TEARDOWN_SLOW_SECONDS:
            return "teardown has not been confirmed; the machine may still be billing"
    if job.state == "running":
        last = as_utc(job.last_heartbeat_at) or as_utc(job.started_at)
        if last and (now - last).total_seconds() > HEARTBEAT_STALE_SECONDS:
            return "no heartbeat from the node for over 5 minutes"
    return None


def job_summary(job: Job, settings: Settings) -> dict[str, Any]:
    resources = job.spec.get("resources", {})
    return {
        "id": job.id,
        "name": job.name,
        "owner": job.owner,
        "state": job.state,
        "outcome": job.outcome,
        "reason": job.reason,
        "exit_code": job.exit_code,
        "infra": resources.get("infra"),
        "accelerators": resources.get("accelerators"),
        "created_at": iso(job.created_at),
        "started_at": iso(job.started_at),
        "finished_at": iso(job.finished_at),
        "last_heartbeat_at": iso(job.last_heartbeat_at),
        "torn_down_at": iso(job.torn_down_at),
        "cancel_requested": job.cancel_requested,
        "attention": attention(job, settings),
    }


def job_detail(job: Job, settings: Settings) -> dict[str, Any]:
    return {
        **job_summary(job, settings),
        "spec": job.spec,
        "host_facts": job.host_facts,
        "events": [{"at": iso(e.at), "kind": e.kind, "message": e.message} for e in job.events],
        "artifacts": [
            {"id": a.id, "path": a.path, "size": a.size, "sha256": a.sha256}
            for a in job.artifacts
            if a.uploaded_at
        ],
    }


class SubmitBody(BaseModel):
    # Either the parsed declaration, or its YAML text.
    spec: dict[str, Any] | None = None
    yaml: str | None = None


class TokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    expires_days: int | None = Field(default=90, ge=1, le=365)


class HeartbeatBody(BaseModel):
    phase: str = Field(default="run", max_length=32)
    message: str = Field(default="", max_length=500)


class ArtifactBody(BaseModel):
    path: str
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FinishBody(BaseModel):
    exit_code: int
    message: str = Field(default="", max_length=2000)


def create_app(
    settings: Settings | None = None,
    orchestrator: Orchestrator | None = None,
    store: ArtifactStore | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings.database_url)
    if settings.auto_migrate:
        migrate.upgrade(engine)
    migrate.require_current(engine)
    sessions = make_session_factory(engine)
    orch = orchestrator or make_orchestrator(settings)
    artifacts = store or make_store(settings)
    authenticator = Authenticator(settings)
    reconciler = Reconciler(sessions, orch, settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if settings.run_reconciler:
            reconciler.start()
        yield
        reconciler.stop()

    app = FastAPI(title="cvr", version="0.1.0", lifespan=lifespan)
    app.state.reconciler = reconciler
    app.state.sessions = sessions

    def db_session() -> Iterator[Session]:
        with sessions.begin() as db:
            yield db

    Db = Annotated[Session, Depends(db_session)]

    def principal(request: Request, db: Db) -> Principal:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "sign in first: send 'Authorization: Bearer <token>'")
        try:
            return authenticator.authenticate(token.strip(), db)
        except AuthError as exc:
            raise HTTPException(401, str(exc)) from exc

    def user(who: Annotated[Principal, Depends(principal)]) -> Principal:
        if who.kind != "user":
            raise HTTPException(403, "a run token cannot be used here")
        return who

    def interactive_user(who: Annotated[Principal, Depends(user)]) -> Principal:
        # Tokens must not mint more tokens: a leaked one could then outlive its revocation.
        if who.via == "token":
            raise HTTPException(403, "sign in through the browser to manage access tokens")
        return who

    User = Annotated[Principal, Depends(user)]

    def run_job(job_id: str, db: Db, who: Annotated[Principal, Depends(principal)]) -> Job:
        if who.kind != "run" or who.subject != job_id:
            raise HTTPException(403, "this endpoint takes the run token of this job")
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "no such job")
        return job

    RunJob = Annotated[Job, Depends(run_job)]

    def get_job(job_id: str, db: Session) -> Job:
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(404, f"no job {job_id}")
        return job

    def refuse_over_active_limits(who: Principal, db: Session) -> None:
        active = select(func.count()).select_from(Job).where(Job.state.not_in(FINAL_STATES))
        per_user = settings.max_active_jobs_per_user
        if per_user and db.scalar(active.where(Job.owner == who.subject)) >= per_user:
            raise HTTPException(
                429,
                f"you already have {per_user} active jobs, the most allowed at once; "
                "wait for one to end or cancel one",
            )
        total = settings.max_active_jobs
        if total and db.scalar(active) >= total:
            raise HTTPException(
                429, f"the platform already has {total} active jobs, the most allowed at once"
            )

    # ---- public -------------------------------------------------------------

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": settings.version}

    @app.get("/v1/auth/config")
    def auth_config() -> dict[str, Any]:
        """What a client needs to start a browser sign-in. Nothing here is secret."""
        if settings.cognito_issuer and settings.cognito_domain:
            return {
                "mode": "cognito",
                "domain": settings.cognito_domain,
                "client_id": settings.cognito_client_id,
            }
        return {"mode": "token"}

    # ---- people and agents --------------------------------------------------

    @app.get("/v1/me")
    def me(who: User) -> dict[str, str]:
        return {"user": who.subject, "via": who.via}

    @app.post("/v1/jobs", status_code=201)
    def submit(body: SubmitBody, who: User, db: Db) -> dict[str, Any]:
        raw: Any = body.spec
        if raw is None and body.yaml is not None:
            try:
                raw = yaml.safe_load(body.yaml)
            except yaml.YAMLError as exc:
                raise HTTPException(422, f"the declaration is not valid YAML: {exc}") from exc
        try:
            spec = validate_spec(
                raw,
                enabled_infra=settings.enabled_infra_set,
                max_runtime_cap=settings.max_runtime_cap_seconds,
            )
        except SpecError as exc:
            raise HTTPException(422, str(exc)) from exc
        refuse_over_active_limits(who, db)

        job_id = "job-" + secrets.token_hex(5)
        run_token = new_token(RUN_PREFIX)
        lifetime = settings.launch_timeout_seconds + spec.max_runtime_seconds + 1800
        job = Job(
            id=job_id,
            name=spec.name,
            owner=who.subject,
            spec=spec.model_dump(exclude_none=True),
            state="launching",
            cluster=f"cvr-{job_id.removeprefix('job-')}",
            run_token_hash=hash_token(run_token),
            run_token_expires_at=utcnow() + dt.timedelta(seconds=lifetime),
        )
        add_event(job, "submitted", f"by {who.subject}")
        db.add(job)
        db.flush()
        task = build_task(spec, job_id=job_id, api_url=settings.public_url, run_token=run_token)
        try:
            job.launch_ref = orch.launch(job.cluster, task)
        except Exception as exc:
            log.exception("launch failed for %s", job_id)
            # Something may have been half-created, so go through teardown regardless.
            begin_teardown(job, "failed", f"launch failed: {str(exc)[:500]}")
        return job_detail(job, settings)

    @app.get("/v1/jobs")
    def list_jobs(
        who: User, db: Db, state: str | None = None, mine: bool = False, limit: int = 50
    ) -> dict[str, Any]:
        query = select(Job).order_by(Job.created_at.desc()).limit(max(1, min(limit, 500)))
        if state == "active":
            query = query.where(Job.state.not_in(FINAL_STATES))
        elif state:
            query = query.where(Job.state == state)
        if mine:
            query = query.where(Job.owner == who.subject)
        return {"jobs": [job_summary(j, settings) for j in db.scalars(query)]}

    @app.get("/v1/jobs/{job_id}")
    def show_job(job_id: str, who: User, db: Db) -> dict[str, Any]:
        return job_detail(get_job(job_id, db), settings)

    @app.post("/v1/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, who: User, db: Db) -> dict[str, Any]:
        job = get_job(job_id, db)
        if job.state not in FINAL_STATES and not job.cancel_requested:
            job.cancel_requested = True
            add_event(job, "cancel_requested", f"by {who.subject}")
        return job_detail(job, settings)

    @app.get("/v1/jobs/{job_id}/logs", response_class=PlainTextResponse)
    def job_logs(job_id: str, who: User, db: Db, tail: int = 200) -> str:
        job = get_job(job_id, db)
        tail = max(0, min(tail, 5000))
        if job.state in ("launching", "running"):
            try:
                return orch.logs(job.cluster, tail)
            except Exception as exc:
                raise HTTPException(502, f"could not read live logs: {str(exc)[:300]}") from exc
        stored = next((a for a in job.artifacts if a.path == RUN_LOG_PATH and a.uploaded_at), None)
        if stored is None:
            return ""
        lines = artifacts.read(job.id, RUN_LOG_PATH).decode(errors="replace").splitlines()
        return "\n".join(lines[-tail:] if tail else lines)

    @app.get("/v1/jobs/{job_id}/artifacts/{artifact_id}")
    def artifact_link(job_id: str, artifact_id: int, who: User, db: Db) -> dict[str, Any]:
        art = db.get(Artifact, artifact_id)
        if art is None or art.job_id != job_id or not art.uploaded_at:
            raise HTTPException(404, "no such artifact")
        url = artifacts.download_url(job_id, art.path)
        return {
            "path": art.path,
            "size": art.size,
            "sha256": art.sha256,
            # With no direct link, fetch the bytes from this API with the same sign-in.
            "url": url or f"{settings.public_url}/v1/jobs/{job_id}/artifacts/{artifact_id}/content",
            "needs_auth": url is None,
        }

    @app.get("/v1/jobs/{job_id}/artifacts/{artifact_id}/content")
    def artifact_content(job_id: str, artifact_id: int, who: User, db: Db) -> Response:
        art = db.get(Artifact, artifact_id)
        if art is None or art.job_id != job_id or not art.uploaded_at:
            raise HTTPException(404, "no such artifact")
        return Response(artifacts.read(job_id, art.path), media_type="application/octet-stream")

    @app.post("/v1/tokens", status_code=201)
    def create_token(
        body: TokenBody, who: Annotated[Principal, Depends(interactive_user)], db: Db
    ) -> dict[str, Any]:
        token = new_token(PAT_PREFIX)
        expires = utcnow() + dt.timedelta(days=body.expires_days) if body.expires_days else None
        row = AccessToken(
            id=secrets.token_hex(4),
            owner=who.subject,
            name=body.name,
            token_hash=hash_token(token),
            expires_at=expires,
        )
        db.add(row)
        # The only time the token itself is shown.
        return {"id": row.id, "name": row.name, "token": token, "expires_at": iso(expires)}

    @app.get("/v1/tokens")
    def list_tokens(who: User, db: Db) -> dict[str, Any]:
        rows = db.scalars(select(AccessToken).where(AccessToken.owner == who.subject))
        return {
            "tokens": [
                {
                    "id": r.id,
                    "name": r.name,
                    "created_at": iso(r.created_at),
                    "expires_at": iso(r.expires_at),
                    "last_used_at": iso(r.last_used_at),
                    "revoked": r.revoked,
                }
                for r in rows
            ]
        }

    @app.delete("/v1/tokens/{token_id}")
    def revoke_token(token_id: str, who: User, db: Db) -> dict[str, Any]:
        row = db.get(AccessToken, token_id)
        if row is None or row.owner != who.subject:
            raise HTTPException(404, "no such token")
        row.revoked = True
        return {"id": row.id, "revoked": True}

    # ---- the collector on the node (run token only) -------------------------

    @app.get("/v1/collector/wheel")
    def collector_wheel(who: Annotated[Principal, Depends(principal)]) -> FileResponse:
        wheel = settings.collector_wheel
        if wheel is None or not wheel.is_file():
            raise HTTPException(503, "this deployment has no collector wheel configured")
        return FileResponse(wheel, media_type="application/zip", filename=wheel.name)

    @app.post("/v1/runs/{job_id}/heartbeat")
    def heartbeat(body: HeartbeatBody, job: RunJob) -> dict[str, Any]:
        now = utcnow()
        job.last_heartbeat_at = now
        if body.phase == "run":
            mark_running(job, now)
        if body.message:
            add_event(job, "node", body.message)
        # The node stops its workload early when it sees this.
        return {"cancel": job.cancel_requested or job.state == "tearing_down"}

    @app.post("/v1/runs/{job_id}/host-facts")
    def host_facts(body: dict[str, Any], job: RunJob) -> dict[str, bool]:
        job.host_facts = body
        return {"ok": True}

    @app.post("/v1/runs/{job_id}/artifacts", status_code=201)
    def start_artifact(body: ArtifactBody, job: RunJob, db: Db) -> dict[str, Any]:
        try:
            path = safe_relative_path(body.path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        art = next((a for a in job.artifacts if a.path == path), None)
        if art is None:
            art = Artifact(path=path, size=body.size, sha256=body.sha256)
            job.artifacts.append(art)
        else:
            art.size, art.sha256, art.uploaded_at = body.size, body.sha256, None
        db.flush()
        target = artifacts.upload_target(job.id, path, settings.public_url)
        return {
            "id": art.id,
            "upload": {
                "url": target.url,
                "method": target.method,
                "headers": target.headers,
                "needs_auth": target.needs_auth,
            },
        }

    @app.put("/v1/runs/{job_id}/blobs/{path:path}")
    async def put_blob(path: str, request: Request, job: RunJob) -> dict[str, bool]:
        if not isinstance(artifacts, LocalStore):
            raise HTTPException(404, "this deployment takes uploads through the storage link")
        try:
            artifacts.write(job.id, path, await request.body())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"ok": True}

    @app.post("/v1/runs/{job_id}/artifacts/{artifact_id}/complete")
    def complete_artifact(artifact_id: int, job: RunJob, db: Db) -> dict[str, Any]:
        art = db.get(Artifact, artifact_id)
        if art is None or art.job_id != job.id:
            raise HTTPException(404, "no such artifact")
        stored = artifacts.size(job.id, art.path)
        if stored != art.size:
            raise HTTPException(409, f"stored size is {stored}, but {art.size} was declared")
        art.uploaded_at = utcnow()
        return {"id": art.id, "path": art.path, "stored": True}

    @app.post("/v1/runs/{job_id}/finish")
    def finish(body: FinishBody, job: RunJob) -> dict[str, bool]:
        """The node says its command has ended and its uploads are done."""
        job.exit_code = body.exit_code
        mark_running(job, utcnow())
        if job.cancel_requested:
            begin_teardown(job, "cancelled", "cancelled on request")
        elif body.exit_code == 0:
            begin_teardown(job, "succeeded", body.message)
        else:
            begin_teardown(job, "failed", body.message or f"command exited with {body.exit_code}")
        return {"ok": True}

    if settings.viewer_dir and settings.viewer_dir.is_dir():
        app.mount("/", StaticFiles(directory=settings.viewer_dir, html=True), name="viewer")

    return app


def main() -> None:
    import os

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    uvicorn.run(
        create_app(),
        host=os.environ.get("CVR_HOST", "127.0.0.1"),
        port=int(os.environ.get("CVR_PORT", "8000")),
        proxy_headers=True,
    )
