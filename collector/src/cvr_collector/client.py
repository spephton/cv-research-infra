from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}


class ApiError(RuntimeError):
    pass


class Client:
    """Talks to the platform API with the job's run token."""

    def __init__(self, api_url: str, job_id: str, token: str, attempts: int = 6) -> None:
        self.api_url = api_url.rstrip("/")
        self.job_id = job_id
        self.token = token
        self.attempts = attempts

    @classmethod
    def from_env(cls) -> Client:
        try:
            return cls(
                os.environ["CVR_API_URL"], os.environ["CVR_JOB_ID"], os.environ["CVR_RUN_TOKEN"]
            )
        except KeyError as exc:
            raise ApiError("missing environment variable %s" % exc) from exc

    def _send(
        self,
        method: str,
        url: str,
        data: Optional[bytes],
        headers: Dict[str, str],
        attempts: Optional[int] = None,
    ) -> bytes:
        if not url.startswith(("http://", "https://")):
            raise ApiError("refusing non-HTTP URL %r" % url)
        attempts = attempts or self.attempts
        last = ""
        for attempt in range(attempts):
            if attempt:
                time.sleep(min(2**attempt, 30))
            req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
                    return resp.read()
            except urllib.error.HTTPError as exc:
                last = "HTTP %s: %s" % (exc.code, exc.read()[:300].decode(errors="replace"))
                if exc.code not in RETRY_STATUSES:
                    break
            except (urllib.error.URLError, OSError) as exc:
                last = str(exc)
        raise ApiError("%s %s failed: %s" % (method, url.split("?")[0], last))

    def post(self, path: str, body: Dict[str, Any], attempts: Optional[int] = None) -> Any:
        raw = self._send(
            "POST",
            "%s/v1/runs/%s/%s" % (self.api_url, self.job_id, path),
            json.dumps(body).encode(),
            {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
            attempts,
        )
        return json.loads(raw or b"null")

    def upload(self, target: Dict[str, Any], data: bytes) -> None:
        headers = dict(target.get("headers") or {})
        if target.get("needs_auth"):
            headers["Authorization"] = "Bearer " + self.token
        self._send(target.get("method", "PUT"), target["url"], data, headers)
