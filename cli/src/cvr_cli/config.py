from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("CVR_CONFIG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "cvr"


@dataclass
class Credentials:
    api_url: str = ""
    # Either a long-lived access token (cvr_pat_...), or a browser sign-in.
    token: str = ""
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0
    domain: str = ""
    client_id: str = ""

    @property
    def expired(self) -> bool:
        return bool(self.access_token) and time.time() > self.expires_at - 60


def _path() -> Path:
    return config_dir() / "credentials.json"


def load() -> Credentials:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return Credentials()
    known = {k: v for k, v in data.items() if k in Credentials.__dataclass_fields__}
    return Credentials(**known)


def save(creds: Credentials) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Create the file private from the start; it holds sign-in tokens.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(asdict(creds), handle, indent=2)
    path.chmod(0o600)
