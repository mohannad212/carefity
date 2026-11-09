"""
app/storage.py
==============

WHY THIS FILE EXISTS
--------------------
Files live in object storage, never in the database: model artifacts (`ml/models/...`), food
photos kept with `images_train` consent (`u/{user_id}/...`, prd/02 §11) and, later, body photos
and exports. Production uses a private Cloudflare R2 bucket (prd/11 I3); development and the
tests use a folder on disk. Both look the same to the code.

HOW IT WORKS
------------
- `Storage` is the interface: `put`, `get`, `delete`, `exists`. Keys are relative paths with
  no `..`, so a key can never escape its bucket or folder.
- `LocalStorage(root)` writes under a folder.
- `R2Storage` speaks R2's S3-compatible API through `boto3`. The bucket is private; downloads
  for the app will use 5-minute signed URLs (prd/02 §11), added with the first route that
  serves a stored file.
- `from_settings` picks one from `STORAGE_BACKEND` (`local` or `r2`).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from app.config import settings


class InvalidKey(ValueError):
    """A key that is absolute or climbs out of its root."""


def check_key(key: str) -> str:
    parts = Path(key).parts
    if not key or key.startswith("/") or ".." in parts:
        raise InvalidKey(key)
    return key


class Storage(Protocol):
    def put(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def exists(self, key: str) -> bool: ...


class LocalStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        return self.root / check_key(key)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)  # readers never see a half-written file

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def list(self, prefix: str) -> Iterator[tuple[str, datetime]]:
        """Every object key under `prefix`, with its last-modified time (the orphan sweep)."""
        base = self.root / prefix
        if not base.exists():
            return
        for path in base.rglob("*"):
            if path.is_file() and not path.name.endswith(".part"):
                key = str(path.relative_to(self.root))
                yield key, datetime.fromtimestamp(path.stat().st_mtime, UTC)


class R2Storage:
    """A private Cloudflare R2 bucket, through its S3-compatible API."""

    def __init__(self, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls) -> R2Storage:  # pragma: no cover - needs R2 credentials (O6)
        import boto3

        client = boto3.client(
            "s3",
            endpoint_url=settings.r2_endpoint,
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            region_name="auto",
        )
        return cls(client, settings.r2_bucket)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.client.put_object(
            Bucket=self.bucket, Key=check_key(key), Body=data, ContentType=content_type
        )

    def get(self, key: str) -> bytes:
        body = self.client.get_object(Bucket=self.bucket, Key=check_key(key))["Body"]
        return bytes(body.read())

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=check_key(key))

    def list(self, prefix: str) -> Iterator[tuple[str, datetime]]:  # pragma: no cover - R2 (O6)
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        )
        for page in pages:
            for obj in page.get("Contents", []):
                yield obj["Key"], obj["LastModified"]

    def presign(self, key: str, ttl_s: int, cache_control: str) -> str:  # pragma: no cover
        """A GET URL valid for `ttl_s` seconds (body photos, prd/02 §5.12)."""
        url: str = self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": check_key(key),
                    "ResponseCacheControl": cache_control},
            ExpiresIn=ttl_s,
        )  # fmt: skip
        return url

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=check_key(key))
        except Exception as exc:
            if getattr(exc, "response", {}).get("Error", {}).get("Code") in ("404", "NoSuchKey"):
                return False
            raise
        return True


def from_settings() -> Storage:
    if settings.storage_backend == "r2":
        return R2Storage.from_settings()
    return LocalStorage(settings.storage_root)
