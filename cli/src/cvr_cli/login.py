"""Browser sign-in: OAuth authorisation code with PKCE and a callback on localhost.

No secret is stored in the tool. The browser signs in on the hosted page, which
redirects to a short-lived local listener with a one-time code; the tool swaps
that code, plus the verifier only it holds, for tokens.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

from .config import Credentials

# Fixed, because the sign-in service only redirects to addresses registered in advance.
CALLBACK_PORT = 8976
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}/callback"


class LoginError(RuntimeError):
    pass


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(domain: str, client_id: str, challenge: str, state: str) -> str:
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "scope": "openid",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{domain.rstrip('/')}/oauth2/authorize?{query}"


def _wait_for_code(state: str, open_browser: Callable[[], None], timeout: float) -> str:
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            params = dict(urllib.parse.parse_qsl(parsed.query))
            if parsed.path != "/callback":
                self.send_error(404)
                return
            if params.get("state") != state:
                result["error"] = "the sign-in reply did not match this request"
            elif "code" in params:
                result["code"] = params["code"]
            else:
                result["error"] = params.get("error_description") or params.get("error", "refused")
            body = b"Signed in. You can close this tab." if "code" in result else b"Sign-in failed."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    try:
        server = HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)
    except OSError as exc:
        raise LoginError(f"port {CALLBACK_PORT} is in use; close what holds it and retry") from exc
    server.timeout = 0.5
    with server:
        threading.Thread(target=open_browser, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if "code" not in result:
        raise LoginError(result.get("error", "timed out waiting for the browser sign-in"))
    return result["code"]


def _store_tokens(creds: Credentials, payload: dict) -> Credentials:
    creds.token = ""
    creds.access_token = payload["access_token"]
    creds.refresh_token = payload.get("refresh_token", creds.refresh_token)
    creds.expires_at = time.time() + float(payload.get("expires_in", 3600))
    return creds


def browser_login(
    creds: Credentials,
    domain: str,
    client_id: str,
    *,
    opener: Callable[[str], object] = webbrowser.open,
    timeout: float = 300,
) -> Credentials:
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(16)
    url = authorize_url(domain, client_id, challenge, state)
    code = _wait_for_code(state, lambda: opener(url), timeout)
    response = httpx.post(
        f"{domain.rstrip('/')}/oauth2/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": verifier,
        },
        timeout=30,
    )
    if response.status_code != 200:
        raise LoginError(f"could not exchange the sign-in code: {response.text[:200]}")
    creds.domain, creds.client_id = domain, client_id
    return _store_tokens(creds, response.json())


def refresh(creds: Credentials) -> Credentials:
    if not creds.refresh_token:
        raise LoginError("the sign-in has expired; run `cvr login`")
    response = httpx.post(
        f"{creds.domain.rstrip('/')}/oauth2/token",
        data={
            "grant_type": "refresh_token",
            "client_id": creds.client_id,
            "refresh_token": creds.refresh_token,
        },
        timeout=30,
    )
    if response.status_code != 200:
        raise LoginError("the sign-in has expired; run `cvr login`")
    return _store_tokens(creds, response.json())
