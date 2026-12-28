"""Pluggable acquisition, discovery, and source unpacker contracts (LLD 01 Section 3)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import html
import re
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from ...warehouse.blobs import BlobStore
from ..connector import Bounds, FetchFailed, PageMissing, SchemaDrift, check_url
from .registry import CITIES, get_source_spec

ArtifactRole = Literal['discovery_page', 'detail_page', 'api_json']
PayloadFormat = Literal['raw_html', 'rendered_dom', 'provider_markdown', 'provider_json']
ExtractionStrategyName = Literal['hydration_json', 'json_ld_dom', 'scoped_dom', 'provider_structured']


@dataclass(frozen=True, slots=True)
class AcquiredPayload:
    url: str
    status: int
    body: bytes
    payload_format: PayloadFormat
    acquisition_provider: str
    acquisition_version: str
    elapsed_ms: int
    cost_usd: Decimal | None = None


class AcquisitionBackend(Protocol):
    """Pluggable web discovery & page-fetching backend (external API or local custom script)."""

    provider_id: str
    version: str

    def search_urls(
        self,
        query_or_seed_url: str,
        *,
        allowed_domains: frozenset[str],
        bounds: Bounds,
        cursor: str | None = None,
    ) -> tuple[Sequence[str], str | None]: ...

    def fetch_content(self, url: str, *, max_bytes: int) -> AcquiredPayload: ...


@dataclass(frozen=True, slots=True)
class DiscoveredRef:
    url: str
    artifact_role: ArtifactRole = 'detail_page'
    discovery_context: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class DiscoveryBatch:
    refs: tuple[DiscoveredRef, ...]
    next_cursor: str | None


class SourceCollector(Protocol):
    source_id: str
    allowed_domains: frozenset[str]

    def discover(self, cursor: str | None, bounds: Bounds, backend: AcquisitionBackend) -> DiscoveryBatch:
        """Discover detail references via direct pagination or search API backend."""


@dataclass(frozen=True, slots=True)
class UnpackedCapture:
    unpacker_name: str
    unpacker_version: str
    extraction_strategy: ExtractionStrategyName
    extracted_json: dict[str, Any]
    has_structured_price_box: bool
    has_coordinate_tokens: bool
    parse_warnings: tuple[str, ...] = ()


class SourceUnpacker(Protocol):
    source_id: str
    unpacker_version: str

    def unpack(
        self,
        payload: bytes,
        *,
        url: str,
        payload_format: PayloadFormat = 'raw_html',
        discovery_context: dict[str, Any] | None = None,
    ) -> UnpackedCapture:
        """Pure function: bytes -> raw JSONB dict. Never accesses network or clock."""


class RegistrySourceCollector:
    """Default ``SourceCollector`` backed by ``SOURCE_REGISTRY`` metadata."""

    def __init__(self, source_id: str, *, query_or_seed_url: str | None = None, city: str = CITIES[0]) -> None:
        spec = get_source_spec(source_id)
        self.spec = spec
        self.source_id = spec.source_id
        self.allowed_domains = spec.allowed_domains
        if spec.cities and city not in spec.cities:
            raise ValueError(f'{source_id} has no results page for {city!r}')
        self.query_or_seed_url = query_or_seed_url or spec.start_url.replace('{city}', spec.cities.get(city, ''))
        self._page_url = spec.page_url and spec.page_url.replace('{city}', spec.cities.get(city, ''))
        self._detail_pattern = re.compile(spec.detail_pattern)

    def _changed(self, page: bytes) -> dict[str, dict[str, str]]:
        if not self.spec.changed_pattern:
            return {}
        found = re.findall(self.spec.changed_pattern, html.unescape(page.decode('utf-8', 'replace')), re.S)
        return {path: {'changed_on': day} for path, day in found if day not in self.spec.bulk_change_days}

    def discover(self, cursor: str | None, bounds: Bounds, backend: AcquisitionBackend) -> DiscoveryBatch:
        urls, next_cursor = backend.search_urls(
            self.query_or_seed_url,
            allowed_domains=self.allowed_domains,
            bounds=bounds,
            cursor=cursor,
        )
        changed = self._changed(getattr(backend, 'search_page', b''))
        refs: list[DiscoveredRef] = []
        seen: set[str] = set()
        for rank, candidate in enumerate(urls, start=1):
            if candidate in seen or not self._detail_pattern.match(candidate):
                continue
            seen.add(candidate)
            refs.append(DiscoveredRef(url=candidate, artifact_role='detail_page',
                                      discovery_context={'list_rank': rank} | changed.get(urlsplit(candidate).path, {})))
        if next_cursor is None and self._page_url:
            before, after = map(re.escape, self._page_url.split('{n}'))
            here = re.fullmatch(f'{before}(\\d+){after}', cursor or '')
            next_cursor = self._page_url.format(n=int(here[1]) + 1 if here else 2)
        return DiscoveryBatch(refs=tuple(refs), next_cursor=next_cursor)


def _capture_id(source_id: str, run_id: str, seq: int, url: str, blob_sha256: str) -> str:
    salt = hashlib.sha256(f'{run_id}\0{seq}\0{url}\0{blob_sha256}'.encode('utf-8')).hexdigest()[:8]
    return f'cap-{source_id}-{seq:05d}-{salt}'


def capture_row(payload: AcquiredPayload, blob_store: BlobStore, unpacker: SourceUnpacker, *, source_id: str,
                run_id: str, seq: int, fetched_at: datetime, artifact_role: ArtifactRole = 'detail_page',
                discovery_context: dict[str, Any] | None = None,
                is_shadow_benchmark: bool = False) -> dict[str, Any]:
    """Store the page, unpack it, and return its ``raw.<source>_captures`` row."""
    blob = blob_store.put_bytes(payload.body)
    unpacked = unpacker.unpack(payload.body, url=payload.url, payload_format=payload.payload_format,
                               discovery_context=discovery_context)
    return {
        'capture_id': _capture_id(source_id, run_id, seq, payload.url, blob.sha256),
        'run_id': run_id,
        'source_url': payload.url,
        'canonical_url': payload.url,
        'acquisition_provider': payload.acquisition_provider,
        'acquisition_version': payload.acquisition_version,
        'payload_format': payload.payload_format,
        'is_shadow_benchmark': is_shadow_benchmark,
        'artifact_role': artifact_role,
        'http_status': payload.status,
        'fetched_at': fetched_at.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
        'fetch_elapsed_ms': payload.elapsed_ms,
        'acquisition_cost_usd': payload.cost_usd,
        'blob_sha256': blob.sha256,
        'blob_uri': blob.uri,
        'unpacker_version': unpacked.unpacker_version,
        'extraction_strategy': unpacked.extraction_strategy,
        'has_structured_price_box': unpacked.has_structured_price_box,
        'has_coordinate_tokens': unpacked.has_coordinate_tokens,
        'extracted_json': unpacked.extracted_json,
        'parse_warnings': list(unpacked.parse_warnings),
    }


def iter_captures(
    collector: SourceCollector,
    backend: AcquisitionBackend,
    blob_store: BlobStore,
    unpacker: SourceUnpacker,
    bounds: Bounds,
    *,
    run_id: str,
    cursor: str | None = None,
    is_shadow_benchmark: bool = False,
    now_fn: Callable[[], datetime] | None = None,
    skip: Collection[str] = (),
) -> Iterator[dict[str, Any]]:
    """Discover, fetch, store and unpack, one ``raw.<source>_captures`` row at a time.

    Rows already yielded are the caller's to keep when the site stops the run. Addresses in ``skip`` are not asked for.
    The list ends at a 404 after its first page, or at two results pages in a row without ads: Rukita now and then
    serves an empty page in the middle of a list.
    """
    clock_now = now_fn or (lambda: datetime.now(timezone.utc))
    at_cursor = cursor
    pages = 0
    fetched_requests = 0
    fetched_bytes = 0
    seq = drift = empty = 0

    while pages < bounds.max_pages:
        try:
            batch = collector.discover(at_cursor, bounds, backend)
        except PageMissing:
            if pages:
                return
            raise
        pages += 1
        empty = 0 if batch.refs else empty + 1
        for ref in batch.refs:
            if ref.url in skip:
                continue
            if fetched_requests >= bounds.max_requests:
                return
            remaining_bytes = bounds.max_bytes - fetched_bytes
            if remaining_bytes <= 0:
                return
            check_url(ref.url, collector.allowed_domains)
            try:
                payload = backend.fetch_content(ref.url, max_bytes=remaining_bytes)
            except FetchFailed:
                fetched_requests += 1
                continue
            fetched_requests += 1
            fetched_bytes += len(payload.body)
            seq += 1
            try:
                yield capture_row(
                    payload, blob_store, unpacker, source_id=collector.source_id, run_id=run_id, seq=seq,
                    fetched_at=clock_now(), artifact_role=ref.artifact_role,
                    discovery_context=ref.discovery_context, is_shadow_benchmark=is_shadow_benchmark)
            except SchemaDrift:  # the page is in the blob store; one odd page is not a redesign
                drift += 1
                if drift >= bounds.max_drift:
                    raise
            else:
                drift = 0
        at_cursor = batch.next_cursor
        if at_cursor is None or empty == 2:
            break
    return


def collect_and_unpack_batch(*args: Any, **options: Any) -> list[dict[str, Any]]:
    return list(iter_captures(*args, **options))


__all__ = [
    'AcquiredPayload',
    'AcquisitionBackend',
    'ArtifactRole',
    'DiscoveredRef',
    'DiscoveryBatch',
    'ExtractionStrategyName',
    'PayloadFormat',
    'RegistrySourceCollector',
    'SourceCollector',
    'SourceUnpacker',
    'UnpackedCapture',
    'capture_row',
    'collect_and_unpack_batch',
    'iter_captures',
]
