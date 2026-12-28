"""Self-hosted bounded HTTP acquisition backend wrapping ``Transport`` / ``RequestsTransport``."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from decimal import Decimal
import time
from urllib.parse import urljoin

from ....contracts import AcquisitionMode, SourcePolicy
from ...connector import Bounds, FetchFailed, PageMissing, StopSource, Transport, check_url
from ...policy import check_acquisition
from ..html import parse_html
from ..http import RequestsTransport
from ..protocol import AcquiredPayload

_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_ACCESS_DENIED = frozenset({401, 403, 429, 451})
_CHALLENGE_MARKERS = (
    b'cf-challenge', b'_cf_chl_opt', b'g-recaptcha', b'h-captcha', b'<title>just a moment', b'vercel security checkpoint',
)  # not "challenge-platform": Cloudflare adds that script to pages it serves in full
_MAX_REDIRECTS = 3


class CustomHttpBackend:
    """Direct-HTTP acquisition backend with strict domain, bounds, policy, and anti-bot checks.

    Never attempts to bypass challenges or access controls; aborts immediately with
    ``StopSource('challenge')`` on any 401/403/429/451 response, ``cf-mitigated`` header,
    or challenge marker in the body.
    """

    provider_id: str = 'custom_http'
    version: str = 'http-1'

    def __init__(
        self,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds | None = None,
        transport: Transport | None = None,
        source_id: str | None = None,
        get_policy: Callable[[str], SourcePolicy | None] | None = None,
        now: datetime | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.allowed_domains = frozenset(allowed_domains)
        self.bounds = bounds or Bounds(regions=('default',))
        self.transport: Transport = transport or RequestsTransport()
        self.source_id = source_id
        self._get_policy = get_policy
        self._now = now
        self._clock = clock
        self._sleep = sleep
        self._started = self._clock()
        self._last_request: float | None = None
        self._requests = 0
        self._bytes = 0
        self.search_page = b''  # the results page read last: some sites date their ads only there
        self._initial_policy: SourcePolicy | None = None
        if self._get_policy is not None and self.source_id is not None:
            self._initial_policy = self._get_policy(self.source_id)

    def _check_policy(self) -> None:
        if self._get_policy is None or self.source_id is None:
            return
        current = self._get_policy(self.source_id)
        if current != self._initial_policy:
            raise StopSource('policy_changed')
        now = self._now or datetime.now(timezone.utc)
        decision = check_acquisition(current, AcquisitionMode.AUTOMATED_FETCH, now=now)
        if not decision:
            raise StopSource(decision.code)

    def _fetch_checked(
        self,
        url: str,
        *,
        allowed_domains: frozenset[str],
        max_bytes: int,
        bounds: Bounds | None = None,
    ) -> AcquiredPayload:
        active_bounds = bounds or self.bounds
        target_url = url
        for _ in range(_MAX_REDIRECTS + 1):
            check_url(target_url, allowed_domains)
            self._check_policy()
            if self._requests >= active_bounds.max_requests:
                raise StopSource('max_requests')
            if self._bytes >= active_bounds.max_bytes:
                raise StopSource('max_bytes')
            wait = (
                0.0
                if self._last_request is None
                else max(0.0, self._last_request + active_bounds.min_delay_seconds - self._clock())
            )
            if self._clock() + wait - self._started >= active_bounds.max_seconds:
                raise StopSource('max_seconds')
            if wait > 0:
                self._sleep(wait)

            remaining = min(max_bytes, active_bounds.max_bytes - self._bytes)
            if remaining <= 0:
                raise StopSource('max_bytes')

            req_start = self._clock()
            self._requests += 1
            try:
                response = self.transport.get(target_url, max_bytes=remaining)
            except OSError:
                raise FetchFailed('connection failed') from None
            finally:
                self._last_request = self._clock()
            elapsed_ms = max(0, int(round((self._last_request - req_start) * 1000)))

            self._bytes += len(response.body)
            if len(response.body) > remaining:
                raise StopSource('max_bytes')

            headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
            lowered_body = response.body.lower()
            if (
                response.status in _ACCESS_DENIED
                or 'cf-mitigated' in headers
                or any(marker in lowered_body for marker in _CHALLENGE_MARKERS)
            ):
                raise StopSource('challenge')

            if response.status in _REDIRECTS:
                location = headers.get('location', '').strip()
                if not location:
                    raise FetchFailed(f'redirect {response.status} missing location')
                target_url = urljoin(target_url, location)
                continue

            if response.status == 404:
                raise PageMissing('status 404')
            if response.status != 200:
                raise FetchFailed(f'status {response.status}')

            return AcquiredPayload(
                url=target_url,
                status=response.status,
                body=response.body,
                payload_format='raw_html',
                acquisition_provider=self.provider_id,
                acquisition_version=self.version,
                elapsed_ms=elapsed_ms,
                cost_usd=Decimal('0'),
            )
        raise FetchFailed('too many redirects')

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload:
        return self._fetch_checked(url, allowed_domains=self.allowed_domains, max_bytes=max_bytes)

    def search_urls(
        self,
        query_or_seed_url: str,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds,
        cursor: str | None = None,
    ) -> tuple[Sequence[str], str | None]:
        effective_domains = self.allowed_domains & allowed_domains if self.allowed_domains else allowed_domains
        page_url = cursor or query_or_seed_url
        payload = self._fetch_checked(
            page_url,
            allowed_domains=effective_domains,
            max_bytes=bounds.max_bytes,
            bounds=bounds,
        )
        self.search_page = payload.body
        document = parse_html(payload.body)
        urls: list[str] = []
        seen: set[str] = set()
        for href in document.links:
            absolute = urljoin(payload.url, href.strip())
            if absolute in seen:
                continue
            try:
                check_url(absolute, effective_domains)
            except StopSource:
                continue
            seen.add(absolute)
            urls.append(absolute)
        return tuple(urls), None


__all__ = ['CustomHttpBackend']
