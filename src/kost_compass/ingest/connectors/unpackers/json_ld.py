"""JSON-LD + scoped DOM unpacker and scoped discovery collectors for Pinhome and Infokost."""

from __future__ import annotations

from collections.abc import Sequence
from html.parser import HTMLParser
import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from ...connector import Bounds
from ..protocol import (
    AcquisitionBackend,
    DiscoveredRef,
    DiscoveryBatch,
    ExtractionStrategyName,
    PayloadFormat,
    UnpackedCapture,
)
from ..registry import get_source_spec
from .scoped_dom import (
    ScriptBlock,
    build_page_meta,
    extract_markdown_title,
    is_valid_float_token,
    parse_scoped_html,
    redact_free_text,
)

_VOID_TAGS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
    'meta', 'param', 'source', 'track', 'wbr',
})
_EXCLUDED_DISCOVERY_TAGS = frozenset({'aside', 'footer'})
_EXCLUDED_DISCOVERY_RE = re.compile(
    r'(?:^|[\s_-])(?:recommend(?:ed|ation)?|related|nearby|similar|carousel|slider|'
    r'rekomendasi|terkait|serupa|lainnya|other[-_]?kost|suggestion)(?:$|[\s_-])',
    re.I,
)
_PRIMARY_RESULTS_RE = re.compile(
    r'(?:^|[\s_-])(?:search[-_]?results?|result[-_]?list|results[-_]?list|'
    r'listing[-_]?results?|primary[-_]?results?|kost[-_]?list|listing[-_]?list)(?:$|[\s_-])',
    re.I,
)
_PINHOME_SALES_PATH_RE = re.compile(
    r'/(?:dijual|rumah-dijual|properti-dijual|kost-dijual|apartemen-dijual|beli|jual)(?:/|$)',
    re.I,
)


def _extract_json_ld_blocks(scripts: list[ScriptBlock]) -> tuple[list[dict[str, Any]], list[str]]:
    blocks: list[dict[str, Any]] = []
    warnings: list[str] = []
    for script in scripts:
        script_type = script.attrs.get('type', '').lower()
        if 'ld+json' not in script_type:
            continue
        raw = script.content.strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except ValueError:
            warnings.append('invalid_json_ld_block')
            continue
        if isinstance(parsed, dict):
            blocks.append(parsed)
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    blocks.append(item)
    return blocks, warnings


def _redact_json_ld_descriptions(node: Any) -> Any:
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key.lower() == 'description' and isinstance(value, str):
                out[key] = redact_free_text(value)
            else:
                out[key] = _redact_json_ld_descriptions(value)
        return out
    if isinstance(node, list):
        return [_redact_json_ld_descriptions(item) for item in node]
    return node


def _iter_json_ld_nodes(blocks: Sequence[dict[str, Any]]):
    for block in blocks:
        yield block
        graph = block.get('@graph')
        if isinstance(graph, list):
            for item in graph:
                if isinstance(item, dict):
                    yield item


def _extract_json_ld_geo(blocks: Sequence[dict[str, Any]]) -> dict[str, str] | None:
    """Extract raw ``geo.latitude`` / ``geo.longitude`` tokens verbatim without repairing them."""
    for node in _iter_json_ld_nodes(blocks):
        geo = node.get('geo')
        candidates = [geo] if isinstance(geo, dict) else []
        candidates.append(node)
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            lat_raw = cand.get('latitude') if 'latitude' in cand else cand.get('lat')
            lon_raw = (
                cand.get('longitude')
                if 'longitude' in cand
                else (cand.get('lng') if 'lng' in cand else cand.get('lon'))
            )
            if lat_raw is not None and lon_raw is not None:
                lat_tok = str(lat_raw).strip()
                lon_tok = str(lon_raw).strip()
                if lat_tok or lon_tok:
                    return {'lat_token': lat_tok, 'lon_token': lon_tok}
    return None


def _extract_json_ld_price_box(blocks: Sequence[dict[str, Any]]) -> str | None:
    for node in _iter_json_ld_nodes(blocks):
        offers = node.get('offers')
        offer_list: list[dict[str, Any]] = []
        if isinstance(offers, dict):
            offer_list = [offers]
        elif isinstance(offers, list):
            offer_list = [item for item in offers if isinstance(item, dict)]
        for offer in offer_list:
            price = offer.get('price')
            if price is None:
                price = offer.get('lowPrice')
            if price is None and isinstance(offer.get('priceSpecification'), dict):
                price = offer['priceSpecification'].get('price')
            if price is None:
                continue
            currency = str(offer.get('priceCurrency') or 'IDR').strip()
            unit = ''
            spec = offer.get('priceSpecification')
            if isinstance(spec, dict):
                unit = str(spec.get('unitText') or spec.get('billingDuration') or '').strip()
            if not unit and offer.get('name'):
                unit = str(offer['name']).strip()
            suffix = f' / {unit}' if unit else ''
            return f'{currency} {price}{suffix}'.strip()
    return None


def _extract_json_ld_description(blocks: Sequence[dict[str, Any]]) -> str | None:
    for node in _iter_json_ld_nodes(blocks):
        desc = node.get('description')
        if isinstance(desc, str) and desc.strip():
            return desc.strip()
    return None


class _ScopedDiscoveryLinkParser(HTMLParser):
    """Extract discovery links from primary results containers while ignoring carousels/related blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.primary_links: list[str] = []
        self.fallback_links: list[str] = []
        self.saw_primary_container = False
        self._stack: list[tuple[str, bool, bool]] = []  # (tag, is_excluded, is_primary)
        self._excluded_depth = 0
        self._primary_depth = 0

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs = {k.lower(): (v or '') for k, v in attrs_list}

        if tag == 'a':
            href = attrs.get('href', '').strip()
            if href and self._excluded_depth == 0:
                if self._primary_depth > 0:
                    self.primary_links.append(href)
                else:
                    self.fallback_links.append(href)

        if tag in _VOID_TAGS:
            return

        tokens = ' '.join(
            attrs.get(name, '')
            for name in ('id', 'class', 'data-testid', 'data-section', 'aria-label')
        ).strip()
        is_excluded = tag in _EXCLUDED_DISCOVERY_TAGS or bool(_EXCLUDED_DISCOVERY_RE.search(tokens))
        is_primary = (not is_excluded) and bool(_PRIMARY_RESULTS_RE.search(tokens))
        if is_excluded:
            self._excluded_depth += 1
        if is_primary:
            self.saw_primary_container = True
            self._primary_depth += 1
        self._stack.append((tag, is_excluded, is_primary))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS or not self._stack:
            return
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == tag:
                _, is_excluded, is_primary = self._stack.pop(idx)
                if is_excluded:
                    self._excluded_depth = max(0, self._excluded_depth - 1)
                if is_primary:
                    self._primary_depth = max(0, self._primary_depth - 1)
                break


def extract_infokost_primary_links(html_payload: bytes | str, base_url: str) -> tuple[str, ...]:
    """Extract Infokost detail URLs strictly from primary search results (excluding carousels)."""
    text = html_payload.decode('utf-8', errors='replace') if isinstance(html_payload, bytes) else html_payload
    parser = _ScopedDiscoveryLinkParser()
    parser.feed(text)
    parser.close()
    raw_links = parser.primary_links if parser.saw_primary_container else parser.fallback_links
    pattern = re.compile(get_source_spec('infokost').detail_pattern)
    urls: list[str] = []
    seen: set[str] = set()
    for href in raw_links:
        absolute = urljoin(base_url, href)
        if absolute not in seen and pattern.match(absolute):
            seen.add(absolute)
            urls.append(absolute)
    return tuple(urls)


def filter_pinhome_rental_urls(urls: Sequence[str]) -> tuple[str, ...]:
    """Keep only Pinhome kost room rental URLs (``/kost/kamar/...``), excluding sales routes."""
    pattern = re.compile(get_source_spec('pinhome').detail_pattern)
    filtered: list[str] = []
    seen: set[str] = set()
    for candidate in urls:
        if candidate in seen:
            continue
        path = urlsplit(candidate).path
        if _PINHOME_SALES_PATH_RE.search(path):
            continue
        if pattern.match(candidate):
            seen.add(candidate)
            filtered.append(candidate)
    return tuple(filtered)


class InfokostCollector:
    """Scoped ``SourceCollector`` for Infokost that ignores recommended/nearby carousels."""

    def __init__(self, *, start_url: str | None = None) -> None:
        spec = get_source_spec('infokost')
        self.spec = spec
        self.source_id: str = spec.source_id
        self.allowed_domains: frozenset[str] = spec.allowed_domains
        self.start_url = start_url or spec.start_url
        self._detail_pattern = re.compile(spec.detail_pattern)

    def discover(self, cursor: str | None, bounds: Bounds, backend: AcquisitionBackend) -> DiscoveryBatch:
        page_url = cursor or self.start_url
        if backend.provider_id in ('custom_http', 'custom_playwright'):
            payload = backend.fetch_content(page_url, max_bytes=bounds.max_bytes)
            urls = extract_infokost_primary_links(payload.body, payload.url)
            next_cursor = None
        else:
            raw_urls, next_cursor = backend.search_urls(
                page_url,
                allowed_domains=self.allowed_domains,
                bounds=bounds,
                cursor=cursor,
            )
            urls = tuple(dict.fromkeys(u for u in raw_urls if self._detail_pattern.match(u)))
        refs = tuple(
            DiscoveredRef(
                url=u,
                artifact_role='detail_page',
                discovery_context={'list_rank': rank, 'scoped_primary_results': True},
            )
            for rank, u in enumerate(urls, start=1)
        )
        return DiscoveryBatch(refs=refs, next_cursor=next_cursor)


class PinhomeCollector:
    """Scoped ``SourceCollector`` for Pinhome that keeps ``/kost/kamar/`` and drops sales routes."""

    def __init__(self, *, start_url: str | None = None) -> None:
        spec = get_source_spec('pinhome')
        self.spec = spec
        self.source_id: str = spec.source_id
        self.allowed_domains: frozenset[str] = spec.allowed_domains
        self.start_url = start_url or spec.start_url

    def discover(self, cursor: str | None, bounds: Bounds, backend: AcquisitionBackend) -> DiscoveryBatch:
        page_url = cursor or self.start_url
        raw_urls, next_cursor = backend.search_urls(
            page_url,
            allowed_domains=self.allowed_domains,
            bounds=bounds,
            cursor=cursor,
        )
        urls = filter_pinhome_rental_urls(raw_urls)
        refs = tuple(
            DiscoveredRef(
                url=u,
                artifact_role='detail_page',
                discovery_context={'list_rank': rank, 'rental_only_filter': True},
            )
            for rank, u in enumerate(urls, start=1)
        )
        return DiscoveryBatch(refs=refs, next_cursor=next_cursor)


class JsonLdDomUnpacker:
    """JSON-LD + scoped DOM unpacker for Pinhome and Infokost.

    Preserves malformed coordinate tokens verbatim in ``dom_blocks.map_pin_raw`` without
    silently repairing them so downstream dbt models can flag ``malformed_coordinate``.
    """

    unpacker_name: str = 'json_ld_dom'
    unpacker_version: str = 'json-ld-1'

    def __init__(self, source_id: str) -> None:
        self.source_id = source_id

    def unpack(
        self,
        payload: bytes,
        *,
        url: str,
        payload_format: PayloadFormat = 'raw_html',
        discovery_context: dict[str, Any] | None = None,
    ) -> UnpackedCapture:
        warnings: list[str] = []

        if payload_format == 'provider_markdown':
            markdown_text = payload.decode('utf-8', errors='replace')
            warnings.extend((
                'markdown_stripped_json_ld_scripts',
                'missing_structured_price_box',
                'missing_coordinate_tokens',
            ))
            extracted = {
                'page_meta': {
                    'title': extract_markdown_title(markdown_text),
                    'canonical_url': url,
                    'og_description': None,
                },
                'hydration': None,
                'json_ld': [],
                'dom_blocks': {
                    'price_box_raw': None,
                    'promo_box_raw': None,
                    'spec_items': [],
                    'map_pin_raw': None,
                    'description_raw': redact_free_text(markdown_text),
                },
                'discovery_context': discovery_context,
            }
            return UnpackedCapture(
                unpacker_name=self.unpacker_name,
                unpacker_version=self.unpacker_version,
                extraction_strategy='json_ld_dom',
                extracted_json=extracted,
                has_structured_price_box=False,
                has_coordinate_tokens=False,
                parse_warnings=tuple(warnings),
            )

        if payload_format == 'provider_json':
            return self._unpack_provider_json(payload, url=url, discovery_context=discovery_context)

        parser = parse_scoped_html(payload)
        raw_blocks, ld_warnings = _extract_json_ld_blocks(parser.scripts)
        warnings.extend(ld_warnings)
        json_ld = [_redact_json_ld_descriptions(block) for block in raw_blocks]

        # Extract coordinates verbatim from JSON-LD first, then DOM map attributes.
        map_pin_raw = _extract_json_ld_geo(raw_blocks) or parser.map_pin_raw
        dom_price = parser.price_boxes[0] if parser.price_boxes else None
        ld_price = _extract_json_ld_price_box(raw_blocks)
        price_box_raw = dom_price or ld_price
        promo_box_raw = parser.promo_boxes[0] if parser.promo_boxes else None

        dom_desc = '\n'.join(parser.descriptions) if parser.descriptions else None
        ld_desc = _extract_json_ld_description(json_ld)
        description_raw = redact_free_text(dom_desc) or ld_desc or redact_free_text(parser.og_description)

        has_price = bool(price_box_raw)
        has_coords = bool(
            map_pin_raw and (map_pin_raw.get('lat_token') and map_pin_raw.get('lon_token'))
        )
        if not json_ld:
            warnings.append('missing_json_ld')
        if not has_price:
            warnings.append('missing_structured_price_box')
        if not has_coords:
            warnings.append('missing_coordinate_tokens')
        elif not (
            is_valid_float_token(map_pin_raw.get('lat_token'))
            and is_valid_float_token(map_pin_raw.get('lon_token'))
        ):
            warnings.append('malformed_coordinate_token')

        extracted = {
            'page_meta': build_page_meta(parser, url),
            'hydration': None,
            'json_ld': json_ld,
            'dom_blocks': {
                'price_box_raw': price_box_raw,
                'promo_box_raw': promo_box_raw,
                'spec_items': parser.spec_items,
                'map_pin_raw': map_pin_raw,
                'description_raw': description_raw,
            },
            'discovery_context': discovery_context,
        }
        return UnpackedCapture(
            unpacker_name=self.unpacker_name,
            unpacker_version=self.unpacker_version,
            extraction_strategy='json_ld_dom',
            extracted_json=extracted,
            has_structured_price_box=has_price,
            has_coordinate_tokens=has_coords,
            parse_warnings=tuple(warnings),
        )

    def _unpack_provider_json(
        self,
        payload: bytes,
        *,
        url: str,
        discovery_context: dict[str, Any] | None,
    ) -> UnpackedCapture:
        warnings: list[str] = []
        try:
            parsed = json.loads(payload.decode('utf-8', errors='replace'))
        except ValueError:
            warnings.append('invalid_provider_json')
            parsed = {}
        blocks: list[dict[str, Any]]
        if isinstance(parsed, dict):
            blocks = [parsed]
        elif isinstance(parsed, list):
            blocks = [item for item in parsed if isinstance(item, dict)]
        else:
            blocks = []
        json_ld = [_redact_json_ld_descriptions(block) for block in blocks]
        map_pin_raw = _extract_json_ld_geo(blocks)
        price_box_raw = _extract_json_ld_price_box(blocks)
        description_raw = _extract_json_ld_description(json_ld)

        has_price = bool(price_box_raw)
        has_coords = bool(
            map_pin_raw and map_pin_raw.get('lat_token') and map_pin_raw.get('lon_token')
        )
        if not has_price:
            warnings.append('missing_structured_price_box')
        if not has_coords:
            warnings.append('missing_coordinate_tokens')
        elif not (
            is_valid_float_token(map_pin_raw.get('lat_token'))
            and is_valid_float_token(map_pin_raw.get('lon_token'))
        ):
            warnings.append('malformed_coordinate_token')

        title = blocks[0].get('name') if blocks and isinstance(blocks[0].get('name'), str) else None
        strategy: ExtractionStrategyName = 'provider_structured'
        extracted = {
            'page_meta': {
                'title': title,
                'canonical_url': url,
                'og_description': None,
            },
            'hydration': None,
            'json_ld': json_ld,
            'dom_blocks': {
                'price_box_raw': price_box_raw,
                'promo_box_raw': None,
                'spec_items': [],
                'map_pin_raw': map_pin_raw,
                'description_raw': description_raw,
            },
            'discovery_context': discovery_context,
        }
        return UnpackedCapture(
            unpacker_name=self.unpacker_name,
            unpacker_version=self.unpacker_version,
            extraction_strategy=strategy,
            extracted_json=extracted,
            has_structured_price_box=has_price,
            has_coordinate_tokens=has_coords,
            parse_warnings=tuple(warnings),
        )


__all__ = [
    'InfokostCollector',
    'JsonLdDomUnpacker',
    'PinhomeCollector',
    'extract_infokost_primary_links',
    'filter_pinhome_rental_urls',
]
