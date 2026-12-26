"""Bounded connector interface. No transport that reaches a network is shipped.

Every request goes through the runner's ``get``, which enforces the domain allowlist,
redirect checks and bounds. A run needs a source policy that grants automated fetching;
no shipped policy does, so no collector is switched on.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urljoin, urlsplit

from ..contracts import AcquisitionMode, SourcePolicy
from .policy import check_acquisition

_REDIRECTS = (301, 302, 303, 307, 308)
_ACCESS_DENIED = (401, 403, 429, 451)
_CHALLENGE_MARKERS = (b'cf-challenge', b'g-recaptcha', b'h-captcha', b'challenge-platform')
_MAX_REDIRECTS = 3


@dataclass(frozen=True, slots=True, kw_only=True)
class Bounds:
    regions: tuple[str, ...]
    max_regions: int = 1
    max_pages: int = 1
    max_requests: int = 30
    max_bytes: int = 2_000_000
    max_seconds: float = 120.0
    min_delay_seconds: float = 10.0
    max_drift: int = 2

    def __post_init__(self) -> None:
        if not 0 < len(self.regions) <= self.max_regions:
            raise ValueError('regions must be non-empty and within max_regions')
        if min(self.max_pages, self.max_requests, self.max_bytes, self.max_drift) < 1 or self.max_seconds <= 0:
            raise ValueError('bounds must be positive')
        if self.min_delay_seconds < 0:
            raise ValueError('min_delay_seconds must not be negative')


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes = b''
    headers: Mapping[str, str] = field(default_factory=dict)  # lowercase names


class Transport(Protocol):
    def get(self, url: str, *, max_bytes: int) -> Response:
        """One request. Must not follow redirects. Raise ``OSError`` on a failed connection."""


class StopSource(Exception):
    """Stop this source now: access denial, challenge, policy change or a bound."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class FetchFailed(Exception):
    """One page or record could not be retrieved. It is never an empty result."""


class SchemaDrift(Exception):
    """Raised by ``parse`` when a payload no longer looks as expected."""


@dataclass(frozen=True, slots=True)
class Page:
    references: tuple[str, ...]
    next_cursor: str | None  # None: nothing further


Get = Callable[[str], bytes]


class Connector(Protocol):
    source_id: str
    allowed_domains: frozenset[str]  # exact host names

    def discover(self, cursor: str | None, bounds: Bounds, get: Get) -> Page: ...
    def fetch(self, reference: str, get: Get) -> bytes: ...
    def parse(self, payload: bytes) -> Sequence[Any]: ...
    def validate(self, record: Any) -> Sequence[str]: ...
    def checkpoint(self, cursor: str | None) -> None: ...


@dataclass(frozen=True, slots=True)
class RunReport:
    """``status`` is complete, bounded, partial, stopped or denied. ``cursor`` is the page
    to resume from; only fully processed pages move it."""

    source_id: str
    status: str
    stop_reason: str | None
    cursor: str | None
    records: tuple[Any, ...]
    counts: dict[str, int]


def check_url(url: str, allowed_domains: frozenset[str]) -> None:
    """HTTPS on the default port to an exactly listed host, without a login."""
    try:
        parts = urlsplit(url)
        allowed = (parts.scheme == 'https' and parts.hostname in allowed_domains
                   and '@' not in parts.netloc and parts.port in (None, 443)
                   and '\\' not in url)
    except ValueError:
        allowed = False
    if not allowed:
        raise StopSource('url_not_allowed')


def run_connector(connector: Connector, transport: Transport, bounds: Bounds, *,
                  get_policy: Callable[[str], SourcePolicy | None], now: datetime,
                  cursor: str | None = None, clock: Callable[[], float] = time.monotonic,
                  sleep: Callable[[float], None] = time.sleep) -> RunReport:
    """Collect up to the bounds. ``get_policy`` is asked again before every request, so a
    changed or withdrawn policy stops the run."""
    source_id = connector.source_id
    counts = dict.fromkeys(('pages', 'requests', 'bytes', 'discovered', 'fetched', 'parsed',
                            'valid', 'invalid', 'failed'), 0)
    records: list[Any] = []

    def report(status: str, reason: str | None) -> RunReport:
        return RunReport(source_id, status, reason, cursor, tuple(records), counts)

    policy = get_policy(source_id)
    decision = check_acquisition(policy, AcquisitionMode.AUTOMATED_FETCH, now=now)
    if not decision:
        return report('denied', decision.code)

    started = clock()
    last_request: float | None = None

    def get(url: str) -> bytes:
        nonlocal last_request
        for _ in range(_MAX_REDIRECTS + 1):
            check_url(url, connector.allowed_domains)
            if get_policy(source_id) != policy:
                raise StopSource('policy_changed')
            if counts['requests'] >= bounds.max_requests:
                raise StopSource('max_requests')
            if counts['bytes'] >= bounds.max_bytes:
                raise StopSource('max_bytes')
            wait = 0.0 if last_request is None else max(0.0, last_request + bounds.min_delay_seconds - clock())
            if clock() + wait - started >= bounds.max_seconds:
                raise StopSource('max_seconds')
            if wait:
                sleep(wait)
            counts['requests'] += 1
            remaining = bounds.max_bytes - counts['bytes']
            try:
                response = transport.get(url, max_bytes=remaining)
            except OSError:
                raise FetchFailed('connection failed') from None
            finally:
                last_request = clock()
            counts['bytes'] += len(response.body)
            if len(response.body) > remaining:
                raise StopSource('max_bytes')
            if response.status in _ACCESS_DENIED:
                raise StopSource('access_denied')
            if 'cf-mitigated' in response.headers or any(m in response.body for m in _CHALLENGE_MARKERS):
                raise StopSource('challenge')
            if response.status in _REDIRECTS:
                url = urljoin(url, response.headers.get('location', ''))
                continue
            if response.status != 200:
                raise FetchFailed(f'status {response.status}')
            return response.body
        raise FetchFailed('too many redirects')

    drift = 0
    incomplete = False
    at = cursor
    try:
        while counts['pages'] < bounds.max_pages:
            try:
                page = connector.discover(at, bounds, get)
            except FetchFailed:
                counts['failed'] += 1
                return report('partial', 'discover_failed')
            except SchemaDrift:
                counts['failed'] += 1
                return report('stopped', 'schema_drift')
            counts['pages'] += 1
            counts['discovered'] += len(page.references)
            page_ok = True
            for reference in page.references:
                try:
                    payload = connector.fetch(reference, get)
                    counts['fetched'] += 1
                    parsed = connector.parse(payload)
                except FetchFailed:
                    counts['failed'] += 1
                    page_ok = False
                    continue
                except SchemaDrift:
                    counts['failed'] += 1
                    page_ok = False
                    drift += 1
                    if drift >= bounds.max_drift:
                        raise StopSource('schema_drift') from None
                    continue
                drift = 0
                counts['parsed'] += len(parsed)
                for record in parsed:
                    if connector.validate(record):
                        counts['invalid'] += 1
                    else:
                        counts['valid'] += 1
                        records.append(record)
            if not page_ok:
                incomplete = True
            at = page.next_cursor
            # A failed record keeps the checkpoint before its page, so a resume retries it.
            if not incomplete:
                cursor = at
                connector.checkpoint(cursor)
            if at is None:
                return report('partial', 'fetch_failed') if incomplete else report('complete', None)
    except StopSource as stop:
        return report('stopped', stop.reason)
    return report('partial', 'fetch_failed') if incomplete else report('bounded', 'max_pages')
