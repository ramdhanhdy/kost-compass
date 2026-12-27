"""Filesystem layout for the production data pipeline."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Self

ENV_DATA_ROOT = 'KOST_DATA_ROOT'
DEFAULT_DATA_ROOT = Path('var/data')
_SAFE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


def safe_name(value: str, label: str) -> str:
    """Reject path-like identifiers so artifacts stay inside the data root."""
    if not _SAFE_NAME.fullmatch(value):
        raise ValueError(f'{label} must match [A-Za-z0-9][A-Za-z0-9._-]*: {value!r}')
    return value


def atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f'{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode('utf-8'))


@dataclass(frozen=True, slots=True)
class DataPaths:
    """All mutable pipeline artifacts live under one configurable root."""

    root: Path

    @classmethod
    def resolve(cls, root: Path | str | None = None) -> Self:
        chosen = Path(root) if root is not None else Path(os.environ.get(ENV_DATA_ROOT, DEFAULT_DATA_ROOT))
        return cls(chosen)

    @property
    def raw_dir(self) -> Path:
        return self.root / 'raw'

    @property
    def staging_dir(self) -> Path:
        return self.root / 'staging'

    @property
    def clean_dir(self) -> Path:
        return self.root / 'clean'

    @property
    def published_dir(self) -> Path:
        return self.root / 'published'

    @property
    def ledger_path(self) -> Path:
        return self.root / 'pipeline.sqlite'

    @property
    def current_pointer(self) -> Path:
        return self.published_dir / 'current.json'

    def ensure(self) -> Self:
        for directory in (self.root, self.raw_dir, self.staging_dir, self.clean_dir, self.published_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    def run_manifest(self, source_id: str, run_id: str) -> Path:
        return self.raw_dir / f'source={safe_name(source_id, "source_id")}' / f'run={safe_name(run_id, "run_id")}' / 'manifest.jsonl'

    def blob(self, sha256: str) -> Path:
        if not re.fullmatch(r'[0-9a-f]{64}', sha256):
            raise ValueError(f'invalid content digest: {sha256!r}')
        return self.raw_dir / 'blobs' / sha256[:2] / sha256

    def staging_file(self, run_id: str) -> Path:
        return self.staging_dir / f'{safe_name(run_id, "run_id")}.jsonl'

    def dataset_dir(self, dataset_version: str) -> Path:
        return self.clean_dir / safe_name(dataset_version, 'dataset_version')

    def published_dataset_dir(self, dataset_version: str) -> Path:
        return self.published_dir / safe_name(dataset_version, 'dataset_version')
