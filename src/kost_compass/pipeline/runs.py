"""SQLite run ledger for pipeline stages, checkpoints and stage reports."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Self

SUCCEEDED = 'succeeded'
FAILED = 'failed'


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(moment: datetime) -> str:
    if moment.utcoffset() is None:
        raise ValueError('timestamp must include a UTC offset')
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def new_run_id(stage: str) -> str:
    return f'{stage}-{utc_now().strftime("%Y%m%dT%H%M%SZ")}-{uuid.uuid4().hex[:8]}'


@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    stage: str
    source_id: str | None
    status: str
    started_at: str
    finished_at: str | None
    cursor: str | None
    counts: dict[str, Any]
    artifact: str | None
    error: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            'run_id': self.run_id,
            'stage': self.stage,
            'source_id': self.source_id,
            'status': self.status,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
            'cursor': self.cursor,
            'counts': self.counts,
            'artifact': self.artifact,
            'error': self.error,
        }


def _record(row: tuple[Any, ...]) -> RunRecord:
    run_id, stage, source_id, status, started_at, finished_at, cursor, counts, artifact, error = row
    return RunRecord(run_id, stage, source_id, status, started_at, finished_at, cursor,
                     json.loads(counts or '{}'), artifact, error)


class RunLedger:
    """One SQLite file records every stage run and source checkpoint."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._db = sqlite3.connect(str(path))
        try:
            self._db.execute('PRAGMA journal_mode = WAL')
            self._db.execute('PRAGMA synchronous = NORMAL')
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def _migrate(self) -> None:
        self._db.executescript(
            '''
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                stage TEXT NOT NULL,
                source_id TEXT,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                cursor TEXT,
                counts_json TEXT NOT NULL DEFAULT '{}',
                artifact TEXT,
                error TEXT
            );
            CREATE INDEX IF NOT EXISTS runs_stage_started ON runs (stage, started_at DESC);
            CREATE TABLE IF NOT EXISTS checkpoints (
                source_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                cursor TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (source_id, stage)
            );
            '''
        )
        self._db.commit()

    def start(self, stage: str, source_id: str | None = None, *, run_id: str | None = None,
              cursor: str | None = None) -> RunRecord:
        run_id = run_id or new_run_id(stage)
        started_at = timestamp(utc_now())
        with self._db:
            self._db.execute(
                'INSERT INTO runs (run_id, stage, source_id, status, started_at, cursor) '
                "VALUES (?, ?, ?, 'running', ?, ?)",
                (run_id, stage, source_id, started_at, cursor),
            )
        return RunRecord(run_id, stage, source_id, 'running', started_at, None, cursor, {}, None, None)

    def finish(self, run_id: str, status: str, *, counts: Mapping[str, Any] | None = None,
               cursor: str | None = None, artifact: str | None = None, error: str | None = None) -> None:
        with self._db:
            updated = self._db.execute(
                'UPDATE runs SET status = ?, finished_at = ?, cursor = COALESCE(?, cursor), '
                'counts_json = ?, artifact = ?, error = ? WHERE run_id = ?',
                (status, timestamp(utc_now()), cursor, json.dumps(dict(counts or {}), sort_keys=True),
                 artifact, error, run_id),
            ).rowcount
        if updated != 1:
            raise ValueError(f'unknown pipeline run: {run_id}')

    def get(self, run_id: str) -> RunRecord | None:
        row = self._db.execute(
            'SELECT run_id, stage, source_id, status, started_at, finished_at, cursor, counts_json, '
            'artifact, error FROM runs WHERE run_id = ?',
            (run_id,),
        ).fetchone()
        return _record(row) if row else None

    def list_runs(self, stage: str | None = None, limit: int = 20) -> tuple[RunRecord, ...]:
        if stage is None:
            rows = self._db.execute(
                'SELECT run_id, stage, source_id, status, started_at, finished_at, cursor, counts_json, '
                'artifact, error FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?',
                (limit,),
            ).fetchall()
        else:
            rows = self._db.execute(
                'SELECT run_id, stage, source_id, status, started_at, finished_at, cursor, counts_json, '
                'artifact, error FROM runs WHERE stage = ? '
                'ORDER BY started_at DESC, rowid DESC LIMIT ?',
                (stage, limit),
            ).fetchall()
        return tuple(_record(row) for row in rows)

    def latest(self, stage: str, status: str = SUCCEEDED) -> RunRecord | None:
        row = self._db.execute(
            'SELECT run_id, stage, source_id, status, started_at, finished_at, cursor, counts_json, '
            'artifact, error FROM runs WHERE stage = ? AND status = ? '
            'ORDER BY started_at DESC, rowid DESC LIMIT 1',
            (stage, status),
        ).fetchone()
        return _record(row) if row else None

    def save_checkpoint(self, source_id: str, stage: str, cursor: str | None) -> None:
        with self._db:
            self._db.execute(
                'INSERT INTO checkpoints (source_id, stage, cursor, updated_at) VALUES (?, ?, ?, ?) '
                'ON CONFLICT(source_id, stage) DO UPDATE SET cursor = excluded.cursor, '
                'updated_at = excluded.updated_at',
                (source_id, stage, cursor, timestamp(utc_now())),
            )

    def get_checkpoint(self, source_id: str, stage: str) -> str | None:
        row = self._db.execute(
            'SELECT cursor FROM checkpoints WHERE source_id = ? AND stage = ?',
            (source_id, stage),
        ).fetchone()
        return row[0] if row else None
