"""Where run artifacts live: an S3 bucket in the deployment, a directory in development."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Protocol


def safe_relative_path(path: str) -> str:
    """Normalise an artifact path, refusing anything that could escape the run's folder."""
    pure = PurePosixPath(path.replace("\\", "/"))
    if pure.is_absolute() or not pure.parts or any(p in ("..", ".", "") for p in pure.parts):
        raise ValueError(f"artifact path {path!r} must be relative, with no '..' parts")
    if len(str(pure)) > 500:
        raise ValueError("artifact path is too long")
    return str(pure)


def object_key(job_id: str, path: str) -> str:
    return f"runs/{job_id}/{safe_relative_path(path)}"


@dataclass
class Upload:
    url: str
    method: str = "PUT"
    headers: dict[str, str] = field(default_factory=dict)
    # True when the URL is this API's own endpoint and needs the caller's bearer token.
    needs_auth: bool = False


class ArtifactStore(Protocol):
    def upload_target(self, job_id: str, path: str, api_url: str) -> Upload: ...
    def size(self, job_id: str, path: str) -> int | None: ...
    def download_url(self, job_id: str, path: str) -> str | None: ...
    def read(self, job_id: str, path: str) -> bytes: ...


class LocalStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _file(self, job_id: str, path: str) -> Path:
        return self.root / object_key(job_id, path)

    def upload_target(self, job_id: str, path: str, api_url: str) -> Upload:
        rel = safe_relative_path(path)
        return Upload(url=f"{api_url}/v1/runs/{job_id}/blobs/{rel}", needs_auth=True)

    def write(self, job_id: str, path: str, data: bytes) -> None:
        target = self._file(job_id, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def size(self, job_id: str, path: str) -> int | None:
        target = self._file(job_id, path)
        return target.stat().st_size if target.is_file() else None

    def download_url(self, job_id: str, path: str) -> str | None:
        return None  # the API streams the bytes itself

    def read(self, job_id: str, path: str) -> bytes:
        return self._file(job_id, path).read_bytes()


class S3Store:
    def __init__(self, bucket: str, endpoint_url: str | None = None) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket
        self.client = boto3.client(
            "s3", endpoint_url=endpoint_url, config=Config(signature_version="s3v4")
        )

    def upload_target(self, job_id: str, path: str, api_url: str) -> Upload:
        url = self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": object_key(job_id, path)},
            ExpiresIn=900,
        )
        return Upload(url=url)

    def size(self, job_id: str, path: str) -> int | None:
        from botocore.exceptions import ClientError

        try:
            head = self.client.head_object(Bucket=self.bucket, Key=object_key(job_id, path))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return int(head["ContentLength"])

    def download_url(self, job_id: str, path: str) -> str | None:
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": object_key(job_id, path)},
            ExpiresIn=900,
        )

    def read(self, job_id: str, path: str) -> bytes:
        obj = self.client.get_object(Bucket=self.bucket, Key=object_key(job_id, path))
        return obj["Body"].read()
