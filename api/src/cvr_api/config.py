from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything comes from CVR_* environment variables, so containers stay stateless."""

    model_config = SettingsConfigDict(env_prefix="CVR_", extra="ignore")

    database_url: str = "sqlite:///./cvr-dev.db"
    # Apply pending migrations when the API starts. Off by default: the deployment
    # runs `cvr-api-migrate upgrade` as its own step, so a failed migration stops a
    # release before the new API serves anything.
    auto_migrate: bool = False
    # The release this process was built from; shown by /healthz.
    version: str = "dev"
    # The URL that GPU nodes and browsers use to reach this API.
    public_url: str = "http://127.0.0.1:8000"

    # Which backend rents machines: "sky" (SkyPilot), or "local" (runs the job as a
    # subprocess on this machine, for development and tests; rents nothing).
    orchestrator: str = "local"
    # Our intention is to support all platforms.
    enabled_infra: str = "runpod,vast"
    launch_timeout_seconds: int = 20 * 60
    max_runtime_cap_seconds: int = 24 * 3600
    reconcile_interval_seconds: float = 10.0
    run_reconciler: bool = True
    sky_autodown_minutes: int = 0
    local_orchestrator_dir: Path = Path("./.cvr-local-runs")

    # Artifact storage: an S3 bucket, or a local directory when no bucket is set.
    artifact_bucket: str | None = None
    artifact_dir: Path = Path("./.cvr-artifacts")
    s3_endpoint_url: str | None = None

    # Sign-in. With no Cognito settings and no dev token, every request is refused.
    cognito_region: str | None = None
    cognito_user_pool_id: str | None = None
    cognito_client_id: str | None = None
    cognito_domain: str | None = (
        None  # hosted sign-in page, e.g. https://x.auth.<region>.amazoncognito.com
    )
    dev_token: str | None = None  # local development only
    # Usernames, comma-separated, that may act on anyone's jobs (for now: cancel them).
    # Everyone else may act only on their own. Anyone signed in may still read every job.
    admins: str = ""

    collector_wheel: Path | None = None
    viewer_dir: Path | None = None

    @property
    def enabled_infra_set(self) -> set[str]:
        return {s.strip().lower() for s in self.enabled_infra.split(",") if s.strip()}

    @property
    def admin_set(self) -> set[str]:
        return {s.strip() for s in self.admins.split(",") if s.strip()}

    @property
    def cognito_issuer(self) -> str | None:
        if self.cognito_region and self.cognito_user_pool_id:
            return f"https://cognito-idp.{self.cognito_region}.amazonaws.com/{self.cognito_user_pool_id}"
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
