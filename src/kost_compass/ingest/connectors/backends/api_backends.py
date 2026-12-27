"""Pluggable external API acquisition backends: ScaleDown, Exa, and Parallel Search."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
import json
import time
from typing import Any

from ...connector import Bounds, FetchFailed, StopSource, check_url
from ..protocol import AcquiredPayload, PayloadFormat

DEFAULT_USER_AGENT = 'KostCompass/0.2'


@dataclass(frozen=True, slots=True)
class ApiHttpResponse:
    """Minimal HTTP response shape returned by ``HttpSend`` callables and test fakes."""

    status_code: int
    text: str
    headers: Mapping[str, str] = field(default_factory=dict)


# send(url, headers=..., json=..., timeout=...) -> response with status_code, headers, text
HttpSend = Callable[..., Any]


def _default_send(url: str, **kwargs: Any) -> Any:
    import requests

    return requests.post(url, allow_redirects=False, **kwargs)


def _to_decimal(value: Any, fallback: Decimal | None) -> Decimal | None:
    if value is None:
        return fallback
    try:
        return Decimal(str(value))
    except Exception:
        return fallback


def _filter_allowed_urls(candidates: Sequence[Any], allowed_domains: frozenset[str]) -> tuple[str, ...]:
    urls: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if not isinstance(item, str):
            continue
        candidate = item.strip()
        if not candidate or candidate in seen:
            continue
        try:
            check_url(candidate, allowed_domains)
        except StopSource:
            continue
        seen.add(candidate)
        urls.append(candidate)
    return tuple(urls)


class _BaseApiAcquisitionBackend:
    """Shared JSON POST transport, error classification, and timing/cost telemetry."""

    provider_id: str = ''
    version: str = ''

    def __init__(
        self,
        *,
        api_key: str | None,
        host: str,
        timeout: float = 30.0,
        default_cost_usd: Decimal | None = None,
        allowed_domains: frozenset[str] | None = None,
        send: HttpSend | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api_key = api_key
        self.host = host.rstrip('/')
        self.timeout = timeout
        self.default_cost_usd = default_cost_usd
        self.allowed_domains = frozenset(allowed_domains) if allowed_domains is not None else None
        self._send = send or _default_send
        self._clock = clock

    def _headers(self) -> dict[str, str]:
        if not self._api_key:
            raise StopSource('unauthorized')
        return {
            'x-api-key': self._api_key,
            'Content-Type': 'application/json',
            'User-Agent': DEFAULT_USER_AGENT,
        }

    def _post_json(self, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
        url = f'{self.host}{path}'
        headers = self._headers()
        start = self._clock()
        try:
            response = self._send(url, headers=headers, json=body, timeout=self.timeout)
        except OSError:
            raise FetchFailed(f'{self.provider_id} connection failed') from None
        elapsed_ms = max(0, int(round((self._clock() - start) * 1000)))
        status = int(response.status_code)
        if status in (401, 403):
            raise StopSource('unauthorized')
        if status == 429:
            raise StopSource('rate_limited')
        if status == 451:
            raise StopSource('challenge')
        if not 200 <= status < 300:
            raise FetchFailed(f'{self.provider_id} HTTP {status}')
        raw_text = response.text if hasattr(response, 'text') else response.content.decode('utf-8', errors='replace')
        try:
            parsed = json.loads(raw_text)
        except ValueError as exc:
            raise FetchFailed(f'{self.provider_id} invalid JSON: {exc}') from exc
        if not isinstance(parsed, dict):
            raise FetchFailed(f'{self.provider_id} reply must be a JSON object')
        return parsed, status, elapsed_ms

    def _enforce_fetch_url(self, url: str) -> None:
        if self.allowed_domains is not None:
            check_url(url, self.allowed_domains)

    @staticmethod
    def _enforce_max_bytes(body: bytes, max_bytes: int) -> bytes:
        if len(body) > max_bytes:
            raise StopSource('max_bytes')
        return body


class ScaleDownAcquisitionBackend(_BaseApiAcquisitionBackend):
    """External ScaleDown search & scrape acquisition backend."""

    provider_id: str = 'scaledown'
    version: str = 'scaledown-scrape-1'

    def __init__(
        self,
        *,
        api_key: str | None = None,
        host: str = 'https://api.scaledown.ai',
        output_format: str = 'markdown',
        timeout: float = 30.0,
        default_cost_usd: Decimal | None = Decimal('0.001000'),
        allowed_domains: frozenset[str] | None = None,
        send: HttpSend | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            api_key=api_key,
            host=host,
            timeout=timeout,
            default_cost_usd=default_cost_usd,
            allowed_domains=allowed_domains,
            send=send,
            clock=clock,
        )
        self.output_format = output_format

    def search_urls(
        self,
        query_or_seed_url: str,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds,
        cursor: str | None = None,
    ) -> tuple[Sequence[str], str | None]:
        payload: dict[str, Any] = {
            'query': query_or_seed_url,
            'domains': sorted(allowed_domains),
            'limit': min(bounds.max_requests, 50),
        }
        if cursor is not None:
            payload['cursor'] = cursor
        data, _, _ = self._post_json('/v1/search', payload)
        raw_results = data.get('results') or data.get('urls') or []
        candidates = [
            item.get('url') if isinstance(item, dict) else item
            for item in raw_results
        ]
        next_cursor = data.get('next_cursor')
        return _filter_allowed_urls(candidates, allowed_domains), (
            str(next_cursor) if next_cursor is not None else None
        )

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload:
        self._enforce_fetch_url(url)
        data, status, elapsed_ms = self._post_json(
            '/v1/scrape',
            {'url': url, 'format': self.output_format},
        )
        cost = _to_decimal(
            data.get('cost_usd') or (data.get('usage') or {}).get('cost_usd'),
            self.default_cost_usd,
        )
        payload_format: PayloadFormat
        if isinstance(data.get('data'), dict) or isinstance(data.get('json'), dict) or self.output_format == 'json':
            structured = data.get('data') if isinstance(data.get('data'), dict) else (
                data.get('json') if isinstance(data.get('json'), dict) else data
            )
            body = json.dumps(structured, ensure_ascii=False, sort_keys=True).encode('utf-8')
            payload_format = 'provider_json'
        else:
            markdown = data.get('markdown') or data.get('content') or data.get('text') or ''
            body = str(markdown).encode('utf-8')
            payload_format = 'provider_markdown'
        self._enforce_max_bytes(body, max_bytes)
        return AcquiredPayload(
            url=str(data.get('url') or url),
            status=int(data.get('http_status') or status),
            body=body,
            payload_format=payload_format,
            acquisition_provider=self.provider_id,
            acquisition_version=self.version,
            elapsed_ms=elapsed_ms,
            cost_usd=cost,
        )


class ExaAcquisitionBackend(_BaseApiAcquisitionBackend):
    """External Exa search & contents acquisition backend."""

    provider_id: str = 'exa'
    version: str = 'exa-search-1'

    def __init__(
        self,
        *,
        api_key: str | None = None,
        host: str = 'https://api.exa.ai',
        return_format: str = 'markdown',
        timeout: float = 30.0,
        default_cost_usd: Decimal | None = Decimal('0.002000'),
        allowed_domains: frozenset[str] | None = None,
        send: HttpSend | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            api_key=api_key,
            host=host,
            timeout=timeout,
            default_cost_usd=default_cost_usd,
            allowed_domains=allowed_domains,
            send=send,
            clock=clock,
        )
        self.return_format = return_format

    def search_urls(
        self,
        query_or_seed_url: str,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds,
        cursor: str | None = None,
    ) -> tuple[Sequence[str], str | None]:
        body: dict[str, Any] = {
            'query': query_or_seed_url,
            'includeDomains': sorted(allowed_domains),
            'numResults': min(bounds.max_requests, 25),
        }
        if cursor is not None:
            body['cursor'] = cursor
        data, _, _ = self._post_json('/search', body)
        results = data.get('results') or []
        candidates = [item.get('url') for item in results if isinstance(item, dict)]
        next_cursor = data.get('nextCursor') or data.get('next_cursor')
        return _filter_allowed_urls(candidates, allowed_domains), (
            str(next_cursor) if next_cursor is not None else None
        )

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload:
        self._enforce_fetch_url(url)
        data, status, elapsed_ms = self._post_json(
            '/contents',
            {'urls': [url], 'text': True},
        )
        results = data.get('results') or []
        if not results or not isinstance(results[0], dict):
            raise FetchFailed('exa returned no content result')
        item = results[0]
        cost_block = data.get('costDollars')
        raw_cost = cost_block.get('total') if isinstance(cost_block, dict) else data.get('cost_usd')
        cost = _to_decimal(raw_cost, self.default_cost_usd)

        payload_format: PayloadFormat
        if self.return_format == 'json':
            body = json.dumps(item, ensure_ascii=False, sort_keys=True).encode('utf-8')
            payload_format = 'provider_json'
        else:
            text = item.get('text') or item.get('markdown') or ''
            body = str(text).encode('utf-8')
            payload_format = 'provider_markdown'
        self._enforce_max_bytes(body, max_bytes)
        return AcquiredPayload(
            url=str(item.get('url') or url),
            status=status,
            body=body,
            payload_format=payload_format,
            acquisition_provider=self.provider_id,
            acquisition_version=self.version,
            elapsed_ms=elapsed_ms,
            cost_usd=cost,
        )


class ParallelAcquisitionBackend(_BaseApiAcquisitionBackend):
    """External Parallel Search & Extract acquisition backend."""

    provider_id: str = 'parallel'
    version: str = 'parallel-search-1'

    def __init__(
        self,
        *,
        api_key: str | None = None,
        host: str = 'https://api.parallel.ai',
        return_format: str = 'markdown',
        timeout: float = 30.0,
        default_cost_usd: Decimal | None = Decimal('0.001500'),
        allowed_domains: frozenset[str] | None = None,
        send: HttpSend | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            api_key=api_key,
            host=host,
            timeout=timeout,
            default_cost_usd=default_cost_usd,
            allowed_domains=allowed_domains,
            send=send,
            clock=clock,
        )
        self.return_format = return_format

    def search_urls(
        self,
        query_or_seed_url: str,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds,
        cursor: str | None = None,
    ) -> tuple[Sequence[str], str | None]:
        body: dict[str, Any] = {
            'objective': query_or_seed_url,
            'source_policy': {'include_domains': sorted(allowed_domains)},
            'max_results': min(bounds.max_requests, 25),
        }
        if cursor is not None:
            body['cursor'] = cursor
        data, _, _ = self._post_json('/v1beta/search', body)
        results = data.get('results') or []
        candidates = [item.get('url') for item in results if isinstance(item, dict)]
        next_cursor = data.get('next_cursor')
        return _filter_allowed_urls(candidates, allowed_domains), (
            str(next_cursor) if next_cursor is not None else None
        )

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload:
        self._enforce_fetch_url(url)
        data, status, elapsed_ms = self._post_json(
            '/v1beta/extract',
            {'urls': [url], 'full_content': True},
        )
        results = data.get('results') or []
        if not results or not isinstance(results[0], dict):
            raise FetchFailed('parallel returned no extract result')
        item = results[0]
        raw_cost = data.get('cost_usd') or (data.get('usage') or {}).get('cost_usd')
        cost = _to_decimal(raw_cost, self.default_cost_usd)

        payload_format: PayloadFormat
        if self.return_format == 'json':
            body = json.dumps(item, ensure_ascii=False, sort_keys=True).encode('utf-8')
            payload_format = 'provider_json'
        else:
            content = item.get('full_content') or item.get('markdown')
            if not content and isinstance(item.get('excerpts'), list):
                content = '\n\n'.join(str(part) for part in item['excerpts'] if part)
            body = str(content or '').encode('utf-8')
            payload_format = 'provider_markdown'
        self._enforce_max_bytes(body, max_bytes)
        return AcquiredPayload(
            url=str(item.get('url') or url),
            status=status,
            body=body,
            payload_format=payload_format,
            acquisition_provider=self.provider_id,
            acquisition_version=self.version,
            elapsed_ms=elapsed_ms,
            cost_usd=cost,
        )


__all__ = [
    'ApiHttpResponse',
    'ExaAcquisitionBackend',
    'HttpSend',
    'ParallelAcquisitionBackend',
    'ScaleDownAcquisitionBackend',
]
