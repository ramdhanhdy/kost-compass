"""Publish a clean dataset as an immutable snapshot with an atomic current pointer."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import DataPaths, atomic_write_text, safe_name

PUBLISHED_FILES = ('listings.jsonl', 'offers.jsonl', 'report.json', 'manifest.json')


def _timestamp(moment: datetime | None) -> str:
    moment = moment or datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def current_publication(paths: DataPaths) -> dict[str, Any] | None:
    pointer = paths.current_pointer
    if not pointer.is_file():
        return None
    try:
        data = json.loads(pointer.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        raise ValueError(f'invalid publication pointer: {pointer}: {error}') from error
    if not isinstance(data, dict) or 'dataset_version' not in data:
        raise ValueError(f'invalid publication pointer: {pointer}')
    return data


def published_listings_path(paths: DataPaths, dataset_version: str | None = None) -> Path:
    if dataset_version is None:
        current = current_publication(paths)
        if current is None:
            raise FileNotFoundError(f'no published dataset under {paths.published_dir}')
        dataset_version = str(current['dataset_version'])
    return paths.published_dataset_dir(safe_name(dataset_version, 'dataset_version')) / 'listings.jsonl'


def publish_dataset(paths: DataPaths, dataset_version: str, *,
                    published_at: datetime | None = None) -> dict[str, Any]:
    """Copy clean artifacts into a published snapshot and swap ``current.json`` atomically."""
    paths.ensure()
    version = safe_name(dataset_version, 'dataset_version')
    source = paths.dataset_dir(version)
    if not source.is_dir():
        raise FileNotFoundError(f'clean dataset not found: {source}')
    missing = [name for name in PUBLISHED_FILES if not (source / name).is_file()]
    if missing:
        raise ValueError(f'clean dataset is missing {", ".join(missing)}: {source}')
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    destination = paths.published_dataset_dir(version)
    if not destination.exists():
        temporary = paths.published_dir / f'.{version}.tmp'
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir(parents=True)
        for name in PUBLISHED_FILES:
            shutil.copyfile(source / name, temporary / name)
        try:
            temporary.replace(destination)
        except FileExistsError:
            shutil.rmtree(temporary, ignore_errors=True)
    pointer = {
        'dataset_version': version,
        'published_at': _timestamp(published_at),
        'counts': manifest.get('counts', {}),
        'sources': manifest.get('sources', {}),
        'files': {name: name for name in PUBLISHED_FILES},
    }
    atomic_write_text(paths.current_pointer, json.dumps(pointer, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
    return pointer
