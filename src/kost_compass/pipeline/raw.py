"""Immutable content-addressed raw captures and per-run manifests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import DataPaths, atomic_write_bytes, atomic_write_text


@dataclass(frozen=True, slots=True)
class RawCapture:
    run_id: str
    source_id: str
    url: str
    fetched_at: str
    status: int
    content_type: str
    sha256: str
    byte_count: int
    blob: str
    adapter: str
    adapter_version: str
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            'run_id': self.run_id,
            'source_id': self.source_id,
            'url': self.url,
            'fetched_at': self.fetched_at,
            'status': self.status,
            'content_type': self.content_type,
            'sha256': self.sha256,
            'byte_count': self.byte_count,
            'blob': self.blob,
            'adapter': self.adapter,
            'adapter_version': self.adapter_version,
            'metadata': dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RawCapture:
        metadata = data.get('metadata')
        return cls(
            run_id=str(data['run_id']),
            source_id=str(data['source_id']),
            url=str(data['url']),
            fetched_at=str(data['fetched_at']),
            status=int(data['status']),
            content_type=str(data['content_type']),
            sha256=str(data['sha256']),
            byte_count=int(data['byte_count']),
            blob=str(data['blob']),
            adapter=str(data['adapter']),
            adapter_version=str(data['adapter_version']),
            metadata=dict(metadata) if isinstance(metadata, Mapping) else {},
        )


def _stamp(moment: datetime | None) -> str:
    moment = moment or datetime.now(timezone.utc)
    if moment.utcoffset() is None:
        raise ValueError('fetched_at must include a UTC offset')
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _blob_bytes(path: Path, payload: bytes) -> None:
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError(f'content digest collision or corrupt blob: {path}')
        return
    atomic_write_bytes(path, payload)


def capture_bytes(
    paths: DataPaths,
    payload: bytes,
    *,
    source_id: str,
    run_id: str,
    url: str,
    fetched_at: datetime | None = None,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
    content_type: str = 'application/octet-stream',
    adapter: str = 'manual',
    adapter_version: str = '1',
    metadata: Mapping[str, Any] | None = None,
) -> RawCapture:
    """Store exact bytes once and append their provenance row to the run manifest."""
    paths.ensure()
    digest = hashlib.sha256(payload).hexdigest()
    blob_path = paths.blob(digest)
    _blob_bytes(blob_path, payload)
    details = dict(metadata or {})
    if headers is not None:
        details['headers'] = {str(key).lower(): str(value) for key, value in headers.items()}
    capture = RawCapture(
        run_id=run_id,
        source_id=source_id,
        url=url,
        fetched_at=_stamp(fetched_at),
        status=status,
        content_type=content_type,
        sha256=digest,
        byte_count=len(payload),
        blob=blob_path.relative_to(paths.root).as_posix(),
        adapter=adapter,
        adapter_version=adapter_version,
        metadata=details,
    )
    manifest = paths.run_manifest(source_id, run_id)
    line = json.dumps(capture.to_dict(), ensure_ascii=False, sort_keys=True) + '\n'
    existing = manifest.read_text(encoding='utf-8') if manifest.exists() else ''
    atomic_write_text(manifest, existing + line)
    return capture


def read_manifest(paths: DataPaths, source_id: str, run_id: str) -> tuple[RawCapture, ...]:
    manifest = paths.run_manifest(source_id, run_id)
    if not manifest.is_file():
        raise FileNotFoundError(f'raw run manifest not found: {manifest}')
    captures: list[RawCapture] = []
    for number, line in enumerate(manifest.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            captures.append(RawCapture.from_dict(json.loads(line)))
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            raise ValueError(f'{manifest}: invalid manifest row {number}: {error}') from error
    return tuple(captures)


def read_bytes(paths: DataPaths, capture: RawCapture) -> bytes:
    blob = paths.root / capture.blob
    try:
        payload = blob.read_bytes()
    except FileNotFoundError as error:
        raise FileNotFoundError(f'raw blob missing for {capture.sha256}: {blob}') from error
    if hashlib.sha256(payload).hexdigest() != capture.sha256:
        raise ValueError(f'raw blob digest mismatch: {blob}')
    return payload
