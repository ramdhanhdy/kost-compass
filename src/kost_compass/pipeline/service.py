"""Stage orchestration for the production data pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .clean import CLEAN_VERSION, clean_staged, write_clean_dataset
from .parse import PARSER_VERSION, parse_captures
from .paths import DataPaths, atomic_write_text
from .publish import current_publication, publish_dataset
from .raw import capture_bytes, read_bytes, read_manifest
from .runs import FAILED, SUCCEEDED, RunLedger, RunRecord, timestamp, utc_now


def _relative(path: Path, paths: DataPaths) -> str:
    return path.relative_to(paths.root).as_posix()


def _finished(ledger: RunLedger, run_id: str) -> RunRecord:
    record = ledger.get(run_id)
    if record is None:
        raise RuntimeError(f'pipeline run disappeared from the ledger: {run_id}')
    return record


def import_raw(paths: DataPaths, ledger: RunLedger, source_file: Path, *, source_id: str,
               format: str = 'listings-jsonl', url: str | None = None,
               metadata: dict[str, Any] | None = None) -> RunRecord:
    """Register a file as an immutable raw capture."""
    paths.ensure()
    run = ledger.start('import-raw', source_id)
    try:
        payload = source_file.read_bytes()
        details = {'format': format, 'filename': source_file.name, **(metadata or {})}
        capture = capture_bytes(
            paths, payload, source_id=source_id, run_id=run.run_id,
            url=url or source_file.resolve().as_uri(),
            content_type='application/x-ndjson' if format == 'listings-jsonl' else 'application/octet-stream',
            adapter='file-import', adapter_version='1', metadata=details,
        )
        ledger.finish(run.run_id, SUCCEEDED,
                      counts={'captures': 1, 'bytes': capture.byte_count},
                      artifact=_relative(paths.run_manifest(source_id, run.run_id), paths))
        return _finished(ledger, run.run_id)
    except BaseException as error:
        ledger.finish(run.run_id, FAILED, error=f'{type(error).__name__}: {error}')
        raise


def parse_run(paths: DataPaths, ledger: RunLedger, raw_run_id: str) -> RunRecord:
    """Parse one raw import run into a staging file."""
    raw_run = ledger.get(raw_run_id)
    if raw_run is None:
        raise ValueError(f'unknown raw run: {raw_run_id}')
    if raw_run.stage not in ('import-raw', 'collect'):
        raise ValueError(f'{raw_run_id} is a {raw_run.stage} run, not a raw capture')
    if raw_run.source_id is None:
        raise ValueError(f'raw run has no source: {raw_run_id}')
    stage_run = ledger.start('parse', raw_run.source_id, cursor=raw_run_id)
    try:
        captures = read_manifest(paths, raw_run.source_id, raw_run_id)
        loaded = [(capture, read_bytes(paths, capture)) for capture in captures]
        result = parse_captures(loaded)
        staging = paths.staging_file(stage_run.run_id)
        lines = ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n' for row in result.stage_rows)
        atomic_write_text(staging, lines)
        ledger.finish(stage_run.run_id, SUCCEEDED,
                      counts={'captures': len(captures), 'rows': result.row_count,
                              'parse_errors': result.error_count},
                      artifact=_relative(staging, paths))
        return _finished(ledger, stage_run.run_id)
    except BaseException as error:
        ledger.finish(stage_run.run_id, FAILED, error=f'{type(error).__name__}: {error}')
        raise


def read_staging(paths: DataPaths, parse_run_id: str) -> tuple[dict[str, Any], ...]:
    path = paths.staging_file(parse_run_id)
    if not path.is_file():
        raise FileNotFoundError(f'staging file not found: {path}')
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f'{path}: invalid staging row {number}: {error}') from error
        if not isinstance(value, dict):
            raise ValueError(f'{path}: staging row {number} must be an object')
        rows.append(value)
    return tuple(rows)


def clean_run(paths: DataPaths, ledger: RunLedger, parse_run_id: str) -> RunRecord:
    """Validate staged rows and write an immutable clean dataset."""
    parse_run = ledger.get(parse_run_id)
    if parse_run is None:
        raise ValueError(f'unknown parse run: {parse_run_id}')
    if parse_run.stage != 'parse':
        raise ValueError(f'{parse_run_id} is a {parse_run.stage} run, not parse')
    stage_run = ledger.start('clean', parse_run.source_id, cursor=parse_run_id)
    try:
        staged = read_staging(paths, parse_run_id)
        parser_version = next((str(row.get('parser_version')) for row in staged
                               if row.get('parser_version')), PARSER_VERSION)
        raw_run_id = parse_run.cursor or ''
        result = clean_staged(staged, raw_run_id=raw_run_id, parser_version=parser_version)
        destination = write_clean_dataset(
            paths, result, raw_run_id=raw_run_id, parse_run_id=parse_run_id,
            parser_version=parser_version, created_at=timestamp(utc_now()),
        )
        ledger.finish(stage_run.run_id, SUCCEEDED, counts={**result.counts, 'sources': len(result.sources)},
                      artifact=_relative(destination, paths))
        return _finished(ledger, stage_run.run_id)
    except BaseException as error:
        ledger.finish(stage_run.run_id, FAILED, error=f'{type(error).__name__}: {error}')
        raise


def publish_latest(paths: DataPaths, ledger: RunLedger, *, dataset_version: str | None = None,
                   clean_run_id: str | None = None) -> dict[str, Any]:
    """Publish a known clean dataset version, or the latest successful clean run."""
    version = dataset_version
    if version is None and clean_run_id is not None:
        clean_run = ledger.get(clean_run_id)
        if clean_run is None or clean_run.stage != 'clean':
            raise ValueError(f'unknown clean run: {clean_run_id}')
        if clean_run.status != SUCCEEDED or not clean_run.artifact:
            raise ValueError(f'clean run did not succeed: {clean_run_id}')
        version = clean_run.artifact.rsplit('/', 1)[-1]
    if version is None:
        clean_run = ledger.latest('clean')
        if clean_run is None or not clean_run.artifact:
            raise ValueError('no successful clean run to publish')
        version = clean_run.artifact.rsplit('/', 1)[-1]
    run = ledger.start('publish', None, cursor=version)
    try:
        pointer = publish_dataset(paths, version)
        ledger.finish(run.run_id, SUCCEEDED, counts=pointer.get('counts', {}),
                      artifact=_relative(paths.published_dataset_dir(version), paths))
        return pointer
    except BaseException as error:
        ledger.finish(run.run_id, FAILED, error=f'{type(error).__name__}: {error}')
        raise


def run_pipeline(paths: DataPaths, ledger: RunLedger, source_file: Path, *, source_id: str,
                 format: str = 'listings-jsonl') -> dict[str, Any]:
    """Run raw import, parse, clean and publish in order."""
    raw_run = import_raw(paths, ledger, source_file, source_id=source_id, format=format)
    parse_run_record = parse_run(paths, ledger, raw_run.run_id)
    clean_run_record = clean_run(paths, ledger, parse_run_record.run_id)
    pointer = publish_latest(paths, ledger, clean_run_id=clean_run_record.run_id)
    return {
        'raw_run': raw_run.to_dict(),
        'parse_run': parse_run_record.to_dict(),
        'clean_run': clean_run_record.to_dict(),
        'publication': pointer,
    }


def status_report(paths: DataPaths, ledger: RunLedger, *, limit: int = 20) -> dict[str, Any]:
    return {
        'data_root': str(paths.root),
        'current': current_publication(paths),
        'runs': [run.to_dict() for run in ledger.list_runs(limit=limit)],
    }


def pipeline_version() -> str:
    return f'{CLEAN_VERSION}/{PARSER_VERSION}'
