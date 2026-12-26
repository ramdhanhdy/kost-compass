"""Local SQLite store. docs/CONTRACTS.md section 7 describes the behavior."""

from __future__ import annotations

from pathlib import Path

from .sqlite import SqliteStore

__all__ = ['open_store']


def open_store(path: Path | None = None) -> SqliteStore:
    """Open or create the store at ``path``. ``None`` keeps everything in memory."""
    return SqliteStore(path)
