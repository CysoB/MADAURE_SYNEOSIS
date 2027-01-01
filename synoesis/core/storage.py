"""Object storage for immutable raw data (bronze layer)."""

from __future__ import annotations

import io
from typing import Protocol

from minio import Minio
from minio.error import S3Error

from synoesis.core.config import Settings


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class MemoryObjectStore:
    """In-memory store, used for dry runs (`synoesis-ingest test`) and unit tests."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects.setdefault(key, data)  # immutable: first write wins

    def get(self, key: str) -> bytes:
        return self.objects[key]

    def remove(self, key: str) -> None:
        self.objects.pop(key, None)

    def exists(self, key: str) -> bool:
        return key in self.objects


class MinioObjectStore:
    def __init__(self, settings: Settings) -> None:
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key.get_secret_value(),
            secure=settings.minio_secure,
        )
        self.bucket = settings.minio_bucket
        if not self.client.bucket_exists(self.bucket):
            self.client.make_bucket(self.bucket)

    def put(self, key: str, data: bytes, content_type: str) -> None:
        # Content-addressed keys: an existing object is never overwritten.
        if self.exists(key):
            return
        self.client.put_object(
            self.bucket, key, io.BytesIO(data), len(data), content_type=content_type
        )

    def remove(self, key: str) -> None:
        self.client.remove_object(self.bucket, key)

    def get(self, key: str) -> bytes:
        response = self.client.get_object(self.bucket, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def exists(self, key: str) -> bool:
        try:
            self.client.stat_object(self.bucket, key)
        except S3Error as exc:
            if exc.code in ("NoSuchKey", "NoSuchObject"):
                return False
            raise  # a store that is down is not an absent object
        return True
