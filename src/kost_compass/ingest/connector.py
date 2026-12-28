"""Bounds, transport and stop reasons shared by everything that fetches pages."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit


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


class PageMissing(FetchFailed):
    """The site answered 404. Past the last results page that is the end of the list."""


class SchemaDrift(Exception):
    """Raised by ``parse`` when a payload no longer looks as expected."""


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
