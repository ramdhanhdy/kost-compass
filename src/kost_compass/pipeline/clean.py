"""Validate and normalize staged rows into an immutable clean dataset."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..contracts import ContractError
from ..ingest.listings import bundle_from_row
from .paths import DataPaths, atomic_write_bytes

CLEAN_VERSION = 'clean-1'


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def jsonl_bytes(rows: Iterable[Mapping[str, Any]]) -> bytes:
    return ''.join(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + '\n' for row in rows).encode('utf-8')


@dataclass(frozen=True, slots=True)
class CleanResult:
    dataset_version: str
    rows: tuple[dict[str, Any], ...]
    offers: tuple[dict[str, Any], ...]
    quarantine: tuple[dict[str, Any], ...]
    counts: dict[str, int]
    sources: dict[str, int]


def _error_details(error: BaseException) -> list[str]:
    if isinstance(error, ContractError):
        return [f'{item.path}: {item.code}' for item in error.errors]
    return [f'{type(error).__name__}: {error}']


def clean_staged(staged: Iterable[Mapping[str, Any]], *, raw_run_id: str,
                 parser_version: str) -> CleanResult:
    """Build validated listing rows and OfferBundles; isolate bad rows in quarantine."""
    rows: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    quarantine: list[dict[str, Any]] = []
    seen: set[str] = set()
    source_counts: Counter[str] = Counter()
    input_rows = 0
    for entry in staged:
        kind = entry.get('kind', 'row')
        if kind == 'error':
            quarantine.append({
                'raw_sha256': entry.get('raw_sha256'),
                'row_index': entry.get('row_index'),
                'source_id': entry.get('source_id'),
                'code': entry.get('code', 'parse_error'),
                'message': entry.get('message', ''),
            })
            continue
        input_rows += 1
        payload = entry.get('payload')
        if not isinstance(payload, Mapping):
            quarantine.append({
                'raw_sha256': entry.get('raw_sha256'),
                'row_index': entry.get('row_index'),
                'source_id': entry.get('source_id'),
                'code': 'invalid_row',
                'message': 'staged payload is not an object',
            })
            continue
        row = dict(payload)
        row_id = row.get('id')
        try:
            bundle = bundle_from_row(row)
            serialized = bundle.to_dict()
        except (ContractError, KeyError, TypeError, ValueError) as error:
            quarantine.append({
                'raw_sha256': entry.get('raw_sha256'),
                'row_index': entry.get('row_index'),
                'source_id': entry.get('source_id'),
                'row_id': row_id,
                'code': 'invalid_row',
                'message': '; '.join(_error_details(error)),
            })
            continue
        key = str(row_id)
        if key in seen:
            quarantine.append({
                'raw_sha256': entry.get('raw_sha256'),
                'row_index': entry.get('row_index'),
                'source_id': entry.get('source_id'),
                'row_id': row_id,
                'code': 'duplicate_id',
                'message': f'{key} appears more than once',
            })
            continue
        seen.add(key)
        rows.append((key, row, serialized))
        source_counts[str(row.get('source', 'unknown'))] += 1
    rows.sort(key=lambda item: item[0])
    clean_rows = tuple(item[1] for item in rows)
    offers = tuple(item[2] for item in rows)
    digest = hashlib.sha256(canonical_bytes({
        'clean_version': CLEAN_VERSION,
        'parser_version': parser_version,
        'rows': clean_rows,
        'offers': offers,
    })).hexdigest()
    counts = {
        'input_rows': input_rows,
        'rooms': len(clean_rows),
        'offers': len(offers),
        'quarantined': len(quarantine),
    }
    return CleanResult(digest, clean_rows, offers, tuple(quarantine), counts, dict(sorted(source_counts.items())))


def write_clean_dataset(paths: DataPaths, result: CleanResult, *, raw_run_id: str,
                        parse_run_id: str, parser_version: str, created_at: str) -> Path:
    destination = paths.dataset_dir(result.dataset_version)
    manifest = {
        'dataset_version': result.dataset_version,
        'clean_version': CLEAN_VERSION,
        'parser_version': parser_version,
        'raw_run_id': raw_run_id,
        'parse_run_id': parse_run_id,
        'created_at': created_at,
        'counts': result.counts,
        'sources': result.sources,
    }
    report = {**manifest, 'quarantine': list(result.quarantine)}
    files = {
        'listings.jsonl': jsonl_bytes(result.rows),
        'offers.jsonl': jsonl_bytes(result.offers),
        'quarantine.jsonl': jsonl_bytes(result.quarantine),
        'manifest.json': (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'),
        'report.json': (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'),
    }
    if destination.exists():
        for name in files:
            if not (destination / name).is_file():
                raise ValueError(f'existing clean dataset is incomplete: {destination}/{name}')
        return destination
    temporary = paths.clean_dir / f'.{result.dataset_version}.tmp'
    if temporary.exists():
        shutil.rmtree(temporary)
    temporary.mkdir(parents=True)
    for name, payload in files.items():
        atomic_write_bytes(temporary / name, payload)
    try:
        temporary.replace(destination)
    except OSError:
        if not destination.exists():
            raise
        shutil.rmtree(temporary, ignore_errors=True)
    return destination
