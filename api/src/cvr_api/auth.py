"""Who is calling.

Three kinds of bearer token, told apart by prefix:
- a Cognito access token (a person signed in through the browser);
- `cvr_pat_...`, a personal access token for agents and headless machines;
- `cvr_run_...`, minted per job for the collector on the GPU node. It can only
  write to its own run, and stops working when the job ends.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

import jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .db import AccessToken, Job, as_utc, utcnow

PAT_PREFIX = "cvr_pat_"
RUN_PREFIX = "cvr_run_"
FINAL_STATES = ("succeeded", "failed", "cancelled")


class AuthError(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    kind: str  # "user" or "run"
    subject: str  # username, or the job id for a run token
    via: str  # "cognito", "token", "dev" or "run"


def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CognitoVerifier:
    def __init__(self, settings: Settings) -> None:
        self.issuer = settings.cognito_issuer
        self.client_id = settings.cognito_client_id
        self._jwks = jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json", cache_keys=True)

    def verify(self, token: str) -> str:
        try:
            key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                options={"require": ["exp", "iss", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"sign-in token rejected: {exc}") from exc
        # Access tokens carry client_id instead of an audience claim.
        if claims.get("token_use") != "access" or claims.get("client_id") != self.client_id:
            raise AuthError("sign-in token is not an access token for this application")
        return str(claims.get("username") or claims["sub"])


class Authenticator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.cognito = CognitoVerifier(settings) if settings.cognito_issuer else None

    def authenticate(self, token: str, db: Session) -> Principal:
        if token.startswith(RUN_PREFIX):
            return self._run(token, db)
        if token.startswith(PAT_PREFIX):
            return self._pat(token, db)
        dev = self.settings.dev_token
        if dev and hmac.compare_digest(token.encode(), dev.encode()):
            return Principal("user", "dev", "dev")
        if self.cognito:
            return Principal("user", self.cognito.verify(token), "cognito")
        raise AuthError("token not recognised")

    def _pat(self, token: str, db: Session) -> Principal:
        row = db.scalar(select(AccessToken).where(AccessToken.token_hash == hash_token(token)))
        if row is None or row.revoked:
            raise AuthError("access token not recognised or revoked")
        expires = as_utc(row.expires_at)
        if expires and expires < utcnow():
            raise AuthError("access token has expired")
        row.last_used_at = utcnow()
        return Principal("user", row.owner, "token")

    def _run(self, token: str, db: Session) -> Principal:
        job = db.scalar(select(Job).where(Job.run_token_hash == hash_token(token)))
        if job is None:
            raise AuthError("run token not recognised")
        if job.state in FINAL_STATES:
            raise AuthError("run token is no longer valid: the job has ended")
        expires = as_utc(job.run_token_expires_at)
        if expires and expires < utcnow():
            raise AuthError("run token has expired")
        return Principal("run", job.id, "run")
