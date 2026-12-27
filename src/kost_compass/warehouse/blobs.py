"""Content-addressed raw blob store (local filesystem and S3/R2-compatible object storage)."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_URI_DIGEST = re.compile(r'([0-9a-f]{64})\.bin(?:$|[?#])')


class BlobIntegrityError(ValueError):
    """Raised when stored blob bytes do not match their content-addressed SHA-256 digest."""


@dataclass(frozen=True, slots=True)
class BlobRef:
    sha256: str
    uri: str
    byte_count: int


class BlobStore(Protocol):
    """Content-addressed object store for exact captured HTTP/API payloads."""

    def put_bytes(self, data: bytes) -> BlobRef: ...
    def get_bytes(self, sha256_or_uri: str) -> bytes: ...
    def exists(self, sha256: str) -> bool: ...


def bytes_digest(data: bytes) -> str:
    """Return canonical ``sha256:<64-hex>`` digest for ``data``."""
    return f'sha256:{hashlib.sha256(data).hexdigest()}'


def _extract_hex_digest(sha256_or_uri: str) -> str:
    candidate = sha256_or_uri.strip()
    if candidate.startswith('sha256:'):
        hex_part = candidate[7:].lower()
        if _HEX64.match(hex_part):
            return hex_part
        raise ValueError(f'invalid sha256 digest: {sha256_or_uri!r}')
    lowered = candidate.lower()
    if _HEX64.match(lowered):
        return lowered
    match = _URI_DIGEST.search(lowered)
    if match:
        return match.group(1)
    raise ValueError(f'could not extract sha256 hex digest from {sha256_or_uri!r}')


def _blob_relative_key(hex_digest: str) -> str:
    return f'raw/blobs/sha256={hex_digest[:2]}/{hex_digest}.bin'


def _encode_bytes(data: bytes, *, compress: bool) -> bytes:
    if not compress:
        return data
    return gzip.compress(data, mtime=0)


def _decode_bytes(stored: bytes, *, compress: bool, expected_hex: str) -> bytes:
    if compress:
        try:
            raw = gzip.decompress(stored)
        except OSError as exc:
            raise BlobIntegrityError(f'corrupted gzip blob for sha256:{expected_hex}: {exc}') from exc
    else:
        raw = stored
    actual_hex = hashlib.sha256(raw).hexdigest()
    if actual_hex != expected_hex:
        raise BlobIntegrityError(
            f'blob digest mismatch: expected sha256:{expected_hex}, got sha256:{actual_hex}'
        )
    return raw


class LocalBlobStore:
    """Content-addressed local lake storing blobs at ``raw/blobs/sha256=<first2>/<64hex>.bin``."""

    def __init__(self, root: Path | str, *, compress: bool = True) -> None:
        self.root = Path(root).resolve()
        self.compress = compress

    def _path_for_hex(self, hex_digest: str) -> Path:
        return self.root / 'raw' / 'blobs' / f'sha256={hex_digest[:2]}' / f'{hex_digest}.bin'

    def _resolve_target(self, sha256_or_uri: str) -> tuple[Path, str]:
        hex_digest = _extract_hex_digest(sha256_or_uri)
        stripped = sha256_or_uri.strip()
        if stripped.startswith('file://'):
            parts = urlsplit(stripped)
            raw_path = unquote(parts.path)
            if os.name == 'nt' and len(raw_path) >= 3 and raw_path[0] == '/' and raw_path[2] == ':':
                raw_path = raw_path[1:]
            return Path(raw_path), hex_digest
        return self._path_for_hex(hex_digest), hex_digest

    def exists(self, sha256: str) -> bool:
        hex_digest = _extract_hex_digest(sha256)
        return self._path_for_hex(hex_digest).is_file()

    def put_bytes(self, data: bytes) -> BlobRef:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError('data must be bytes')
        raw = bytes(data)
        digest = bytes_digest(raw)
        hex_digest = digest[7:]
        target = self._path_for_hex(hex_digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            encoded = _encode_bytes(raw, compress=self.compress)
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix='.tmp-', suffix='.bin')
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, 'wb') as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, target)
            except BaseException:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise
        return BlobRef(sha256=digest, uri=target.resolve().as_uri(), byte_count=len(raw))

    def get_bytes(self, sha256_or_uri: str) -> bytes:
        target, hex_digest = self._resolve_target(sha256_or_uri)
        if not target.is_file():
            raise FileNotFoundError(f'blob not found: {target}')
        stored = target.read_bytes()
        return _decode_bytes(stored, compress=self.compress, expected_hex=hex_digest)


def _is_not_found_error(exc: Exception) -> bool:
    if isinstance(exc, (KeyError, FileNotFoundError)):
        return True
    response = getattr(exc, 'response', None)
    if isinstance(response, dict):
        code = str(response.get('Error', {}).get('Code', ''))
        status = response.get('ResponseMetadata', {}).get('HTTPStatusCode')
        if code in {'404', 'NoSuchKey', 'NotFound'} or status == 404:
            return True
    return False


class S3CompatibleBlobStore:
    """S3 / Cloudflare R2 content-addressed blob store with lazy ``boto3`` import."""

    def __init__(
        self,
        bucket: str,
        *,
        prefix: str = '',
        endpoint_url: str | None = None,
        region_name: str = 'auto',
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        compress: bool = True,
        client: Any | None = None,
    ) -> None:
        if not bucket or not bucket.strip():
            raise ValueError('bucket must be non-empty')
        self.bucket = bucket.strip()
        cleaned_prefix = prefix.strip('/')
        self.prefix = f'{cleaned_prefix}/' if cleaned_prefix else ''
        self.endpoint_url = endpoint_url
        self.region_name = region_name
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self.compress = compress
        self._client_obj = client

    def _client(self) -> Any:
        if self._client_obj is None:
            import boto3

            kwargs: dict[str, Any] = {'region_name': self.region_name}
            if self.endpoint_url:
                kwargs['endpoint_url'] = self.endpoint_url
            if self._access_key_id is not None:
                kwargs['aws_access_key_id'] = self._access_key_id
            if self._secret_access_key is not None:
                kwargs['aws_secret_access_key'] = self._secret_access_key
            self._client_obj = boto3.client('s3', **kwargs)
        return self._client_obj

    def _key_for_hex(self, hex_digest: str) -> str:
        return f'{self.prefix}{_blob_relative_key(hex_digest)}'

    def _resolve_bucket_key(self, sha256_or_uri: str) -> tuple[str, str, str]:
        hex_digest = _extract_hex_digest(sha256_or_uri)
        stripped = sha256_or_uri.strip()
        if stripped.startswith('s3://'):
            parts = urlsplit(stripped)
            bucket = parts.netloc or self.bucket
            key = parts.path.lstrip('/')
            return bucket, key, hex_digest
        return self.bucket, self._key_for_hex(hex_digest), hex_digest

    def exists(self, sha256: str) -> bool:
        hex_digest = _extract_hex_digest(sha256)
        key = self._key_for_hex(hex_digest)
        try:
            self._client().head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            if _is_not_found_error(exc):
                return False
            raise

    def put_bytes(self, data: bytes) -> BlobRef:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError('data must be bytes')
        raw = bytes(data)
        digest = bytes_digest(raw)
        hex_digest = digest[7:]
        key = self._key_for_hex(hex_digest)
        uri = f's3://{self.bucket}/{key}'
        if not self.exists(digest):
            encoded = _encode_bytes(raw, compress=self.compress)
            self._client().put_object(
                Bucket=self.bucket,
                Key=key,
                Body=encoded,
                ContentEncoding='gzip' if self.compress else 'identity',
                Metadata={'sha256': hex_digest, 'uncompressed-bytes': str(len(raw))},
            )
        return BlobRef(sha256=digest, uri=uri, byte_count=len(raw))

    def get_bytes(self, sha256_or_uri: str) -> bytes:
        bucket, key, hex_digest = self._resolve_bucket_key(sha256_or_uri)
        try:
            response = self._client().get_object(Bucket=bucket, Key=key)
        except Exception as exc:
            if _is_not_found_error(exc):
                raise FileNotFoundError(f'blob not found: s3://{bucket}/{key}') from exc
            raise
        body = response['Body']
        stored = body.read() if hasattr(body, 'read') else bytes(body)
        return _decode_bytes(stored, compress=self.compress, expected_hex=hex_digest)


__all__ = [
    'BlobIntegrityError',
    'BlobRef',
    'BlobStore',
    'LocalBlobStore',
    'S3CompatibleBlobStore',
    'bytes_digest',
]
