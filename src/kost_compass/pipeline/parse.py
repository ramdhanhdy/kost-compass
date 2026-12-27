"""Parse immutable raw captures into staged records without network access."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .raw import RawCapture

PARSER_VERSION = 'listings-jsonl-1'
SUPPORTED_FORMATS = ('listings-jsonl', 'html')


@dataclass(frozen=True, slots=True)
class ParseResult:
    stage_rows: tuple[dict[str, Any], ...]
    row_count: int
    error_count: int


def staged_row(capture: RawCapture, index: int, row: dict[str, Any], *,
               parser_version: str = PARSER_VERSION) -> dict[str, Any]:
    return {
        'kind': 'row',
        'source_run_id': capture.run_id,
        'raw_sha256': capture.sha256,
        'source_id': capture.source_id,
        'row_index': index,
        'parser_version': parser_version,
        'payload': row,
    }


def staged_error(capture: RawCapture, index: int, code: str, message: str, *,
                 parser_version: str = PARSER_VERSION) -> dict[str, Any]:
    return {
        'kind': 'error',
        'source_run_id': capture.run_id,
        'raw_sha256': capture.sha256,
        'source_id': capture.source_id,
        'row_index': index,
        'parser_version': parser_version,
        'code': code,
        'message': message,
    }


def parse_capture(capture: RawCapture, payload: bytes, *, format: str | None = None) -> ParseResult:
    """Turn one capture body into staged rows or row-level parse errors."""
    chosen = format or str(capture.metadata.get('format', 'listings-jsonl'))
    if chosen not in SUPPORTED_FORMATS:
        raise ValueError(f'unsupported capture format: {chosen!r}')
    if chosen == 'html':
        if capture.status != 200:
            return ParseResult((), 0, 0)
        from ..ingest.connectors import parse_html_capture

        parser_version = f'{capture.adapter}-{capture.adapter_version}'
        try:
            row = parse_html_capture(capture.source_id, capture.url, capture.fetched_at, payload)
        except ValueError as error:
            return ParseResult((staged_error(capture, 0, 'invalid_html', str(error),
                                             parser_version=parser_version),), 0, 1)
        if row is None:
            return ParseResult((), 0, 0)
        return ParseResult((staged_row(capture, 1, row, parser_version=parser_version),), 1, 0)
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        return ParseResult((staged_error(capture, 0, 'invalid_encoding', str(error)),), 0, 1)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            errors.append(staged_error(capture, number, 'invalid_json', str(error)))
            continue
        if not isinstance(value, dict):
            errors.append(staged_error(capture, number, 'invalid_row', 'row must be a JSON object'))
            continue
        rows.append(staged_row(capture, number, value))
    return ParseResult(tuple(rows + errors), len(rows), len(errors))


def parse_captures(captures: Sequence[tuple[RawCapture, bytes]], *,
                   format: str | None = None) -> ParseResult:
    staged: list[dict[str, Any]] = []
    rows = errors = 0
    for capture, payload in captures:
        result = parse_capture(capture, payload, format=format)
        staged.extend(result.stage_rows)
        rows += result.row_count
        errors += result.error_count
    return ParseResult(tuple(staged), rows, errors)
