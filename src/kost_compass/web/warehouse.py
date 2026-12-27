"""The app's read side of the warehouse: published offers, and one connection that heals itself."""

from __future__ import annotations

import time
from collections.abc import Callable
from threading import Lock
from typing import Any

from ..contracts import OfferBundle
from ..ingest.listings import bundle_from_json
from ..warehouse import connect_warehouse

_KEEP_SECONDS = 300  # the warehouse changes about once a day


class LiveConnection:
    """A shared autocommit connection, opened again after the database restarts."""

    def __init__(self, dsn: str | None, connect: Callable[[str | None], Any] = connect_warehouse):
        self._dsn, self._connect, self._lock, self._conn = dsn, connect, Lock(), None

    def cursor(self) -> Any:
        with self._lock:
            if self._conn is None or self._conn.closed:
                self._conn = self._connect(self._dsn)
                self._conn.autocommit = True
            return self._conn.cursor()

    def commit(self) -> None:
        """Every statement commits itself."""


class PublishedOffers:
    """Every published offer, read again when the copy is old."""

    def __init__(self, conn: LiveConnection, clock: Callable[[], float] = time.monotonic):
        self._conn, self._clock, self._lock = conn, clock, Lock()
        self._offers: tuple[OfferBundle, ...] = ()
        self._read_at: float | None = None

    def __call__(self) -> tuple[OfferBundle, ...]:
        with self._lock:
            if self._read_at is None or self._clock() - self._read_at > _KEEP_SECONDS:
                with self._conn.cursor() as cursor:
                    cursor.execute('SELECT listing::text FROM marts.fct_active_offers ORDER BY offer_id')
                    self._offers = tuple(bundle_from_json(listing) for (listing,) in cursor.fetchall())
                self._read_at = self._clock()
            return self._offers
