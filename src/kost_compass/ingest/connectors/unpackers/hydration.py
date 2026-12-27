"""Hydration JSON unpacker for Next.js / Nuxt / SPA sites (Mamikos, Rukita, Cove)."""

from __future__ import annotations

import json
import re
from typing import Any

from ..protocol import ExtractionStrategyName, PayloadFormat, UnpackedCapture
from .scoped_dom import (
    ScriptBlock,
    build_page_meta,
    extract_markdown_title,
    is_valid_float_token,
    parse_scoped_html,
    redact_free_text,
)

_HYDRATION_ASSIGN_RE = re.compile(
    r'(?:window\.)?(?:__NUXT__|__INITIAL_STATE__|__PRELOADED_STATE__|__NEXT_DATA__)\s*=\s*',
)
_JS_UNDEFINED_RE = re.compile(r':\s*undefined\b')

_ROOM_ARRAY_KEYS = frozenset({'rooms', 'room_types', 'roomtypes', 'variants', 'room_variants', 'units'})
_BASE_PRICE_KEYS = (
    'price_title_format', 'base_price', 'monthly_price', 'price_monthly', 'regular_price',
    'ordinary_price', 'normal_price', 'rent_price', 'price_monthly_raw', 'monthly_rent', 'price',
)
_PROMO_PRICE_KEYS = (
    'promo_price_format', 'promo_price', 'discount_price', 'discounted_price',
    'first_month_price', 'special_price', 'advertised_promo_price', 'promo_rent',
)
_DESC_KEYS = frozenset({
    'description', 'owner_description', 'room_description', 'building_description',
    'about', 'notes', 'remark', 'remarks', 'summary', 'description_raw',
})


def _extract_balanced_json_object(text: str, start_idx: int) -> str | None:
    """Extract a balanced ``{...}`` or ``[...]`` substring starting at ``start_idx``."""
    length = len(text)
    idx = start_idx
    while idx < length and text[idx].isspace():
        idx += 1
    if idx >= length or text[idx] not in '{[':
        return None
    open_ch = text[idx]
    close_ch = '}' if open_ch == '{' else ']'
    depth = 0
    in_string: str | None = None
    escaped = False
    for pos in range(idx, length):
        ch = text[pos]
        if in_string is not None:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == in_string:
                in_string = None
            continue
        if ch in ('"', "'"):
            in_string = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[idx:pos + 1]
    return None


def _loads_tolerant_json(raw: str) -> Any | None:
    stripped = raw.strip().rstrip(';').strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        cleaned = _JS_UNDEFINED_RE.sub(': null', stripped)
        try:
            return json.loads(cleaned)
        except ValueError:
            return None


def extract_hydration_payload(scripts: list[ScriptBlock]) -> tuple[dict[str, Any] | None, list[str]]:
    """Extract Next.js ``__NEXT_DATA__``, ``window.__NUXT__``, or JSON state scripts before stripping."""
    warnings: list[str] = []

    # Priority 1: <script id="__NEXT_DATA__"> or <script id="__NUXT_DATA__">
    for script in scripts:
        script_id = script.attrs.get('id', '').strip()
        if script_id in ('__NEXT_DATA__', '__NUXT_DATA__'):
            parsed = _loads_tolerant_json(script.content)
            if isinstance(parsed, dict):
                return parsed, warnings
            warnings.append(f'invalid_hydration_script:{script_id}')

    # Priority 2: inline assignment window.__NUXT__ = {...} / window.__INITIAL_STATE__ = {...}
    for script in scripts:
        script_type = script.attrs.get('type', '').lower()
        if 'ld+json' in script_type:
            continue
        match = _HYDRATION_ASSIGN_RE.search(script.content)
        if match:
            snippet = _extract_balanced_json_object(script.content, match.end())
            if snippet:
                parsed = _loads_tolerant_json(snippet)
                if isinstance(parsed, dict):
                    return parsed, warnings
                warnings.append('invalid_hydration_assignment')

    # Priority 3: generic <script type="application/json"> (not ld+json)
    for script in scripts:
        script_type = script.attrs.get('type', '').lower()
        if script_type == 'application/json':
            parsed = _loads_tolerant_json(script.content)
            if isinstance(parsed, dict):
                return parsed, warnings
            warnings.append('invalid_application_json_script')

    return None, warnings


def _redact_hydration_descriptions(node: Any) -> Any:
    """Return a copy of the hydration structure with free-text description values PII-redacted."""
    if isinstance(node, dict):
        result: dict[str, Any] = {}
        for key, value in node.items():
            if isinstance(value, str) and key.lower() in _DESC_KEYS:
                result[key] = redact_free_text(value)
            else:
                result[key] = _redact_hydration_descriptions(value)
        return result
    if isinstance(node, list):
        return [_redact_hydration_descriptions(item) for item in node]
    return node


def _walk_dicts(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_dicts(item)


def _extract_rooms(hydration: dict[str, Any]) -> list[dict[str, Any]]:
    for mapping in _walk_dicts(hydration):
        for key, value in mapping.items():
            if key.lower() in _ROOM_ARRAY_KEYS and isinstance(value, list):
                dict_items = [item for item in value if isinstance(item, dict)]
                if dict_items:
                    return dict_items
    return []


def _format_price_token(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, dict):
        for subkey in ('price_title_format', 'monthly', 'base', 'amount', 'raw', 'display', 'value'):
            candidate = _format_price_token(value.get(subkey))
            if candidate:
                return candidate
    return None


def _extract_prices_from_hydration(hydration: dict[str, Any]) -> tuple[str | None, str | None]:
    base_price: str | None = None
    promo_price: str | None = None

    for mapping in _walk_dicts(hydration):
        if base_price is None:
            for key in _BASE_PRICE_KEYS:
                if key in mapping:
                    token = _format_price_token(mapping[key])
                    if token:
                        base_price = token
                        break
        if promo_price is None:
            for key in _PROMO_PRICE_KEYS:
                if key in mapping:
                    token = _format_price_token(mapping[key])
                    if token:
                        promo_price = token
                        break
            if promo_price is None and isinstance(mapping.get('price'), dict):
                for subkey in ('promo', 'discount', 'discounted', 'first_month'):
                    token = _format_price_token(mapping['price'].get(subkey))
                    if token:
                        promo_price = token
                        break
        if base_price is not None and promo_price is not None:
            break

    return base_price, promo_price


def _extract_coords_from_hydration(hydration: dict[str, Any]) -> dict[str, str] | None:
    for mapping in _walk_dicts(hydration):
        lat_raw = mapping.get('latitude') if 'latitude' in mapping else mapping.get('lat')
        lon_raw = (
            mapping.get('longitude')
            if 'longitude' in mapping
            else (mapping.get('lng') if 'lng' in mapping else mapping.get('lon'))
        )
        if lat_raw is not None and lon_raw is not None:
            lat_tok = str(lat_raw).strip()
            lon_tok = str(lon_raw).strip()
            if lat_tok and lon_tok:
                return {'lat_token': lat_tok, 'lon_token': lon_tok}
    return None


def _extract_description_from_hydration(hydration: dict[str, Any]) -> str | None:
    for mapping in _walk_dicts(hydration):
        for key, value in mapping.items():
            if key.lower() in _DESC_KEYS and isinstance(value, str) and value.strip():
                return value.strip()
    return None


class HydrationJsonUnpacker:
    """Extract Next.js / Nuxt / SPA hydration payloads for Mamikos, Rukita, and Cove.

    Preserves multi-room arrays (``rooms``), separates base vs. promo rent, preserves
    raw coordinate tokens, PII-redacts descriptions, and accurately detects when a
    markdown-flattened API payload stripped ``<script>`` coordinates or price boxes.
    """

    unpacker_name: str = 'hydration_json'
    unpacker_version: str = 'hydration-1'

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
                'markdown_stripped_hydration_scripts',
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
                'rooms': [],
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
                extraction_strategy='hydration_json',
                extracted_json=extracted,
                has_structured_price_box=False,
                has_coordinate_tokens=False,
                parse_warnings=tuple(warnings),
            )

        if payload_format == 'provider_json':
            return self._unpack_provider_json(payload, url=url, discovery_context=discovery_context)

        parser = parse_scoped_html(payload)
        raw_hydration, script_warnings = extract_hydration_payload(parser.scripts)
        warnings.extend(script_warnings)

        hydration = _redact_hydration_descriptions(raw_hydration) if raw_hydration is not None else None
        rooms = _extract_rooms(hydration) if hydration is not None else []

        hyd_price: str | None = None
        hyd_promo: str | None = None
        hyd_coords: dict[str, str] | None = None
        hyd_desc: str | None = None
        if hydration is not None:
            hyd_price, hyd_promo = _extract_prices_from_hydration(hydration)
            hyd_coords = _extract_coords_from_hydration(hydration)
            hyd_desc = _extract_description_from_hydration(hydration)
        else:
            warnings.append('missing_hydration_payload')

        price_box_raw = hyd_price or (parser.price_boxes[0] if parser.price_boxes else None)
        promo_box_raw = hyd_promo or (parser.promo_boxes[0] if parser.promo_boxes else None)
        map_pin_raw = hyd_coords or parser.map_pin_raw
        dom_desc = '\n'.join(parser.descriptions) if parser.descriptions else None
        description_raw = hyd_desc or redact_free_text(dom_desc) or redact_free_text(parser.og_description)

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

        extracted = {
            'page_meta': build_page_meta(parser, url),
            'hydration': hydration,
            'rooms': rooms,
            'json_ld': [],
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
            extraction_strategy='hydration_json',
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
        raw_obj = _loads_tolerant_json(payload.decode('utf-8', errors='replace'))
        if not isinstance(raw_obj, dict):
            warnings.append('invalid_provider_json')
            raw_obj = None

        hydration = _redact_hydration_descriptions(raw_obj) if raw_obj is not None else None
        rooms = _extract_rooms(hydration) if hydration is not None else []
        price_box_raw, promo_box_raw = (
            _extract_prices_from_hydration(hydration) if hydration is not None else (None, None)
        )
        map_pin_raw = _extract_coords_from_hydration(hydration) if hydration is not None else None
        description_raw = _extract_description_from_hydration(hydration) if hydration is not None else None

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

        title = None
        canonical_url = url
        if isinstance(hydration, dict):
            for key in ('title', 'name', 'building_name', 'room_title'):
                if isinstance(hydration.get(key), str) and hydration[key].strip():
                    title = hydration[key].strip()
                    break
            if isinstance(hydration.get('canonical_url'), str) and hydration['canonical_url'].strip():
                canonical_url = hydration['canonical_url'].strip()

        strategy: ExtractionStrategyName = 'provider_structured'
        extracted = {
            'page_meta': {
                'title': title,
                'canonical_url': canonical_url,
                'og_description': None,
            },
            'hydration': hydration,
            'rooms': rooms,
            'json_ld': [],
            'dom_blocks': {
                'price_box_raw': price_box_raw,
                'promo_box_raw': promo_box_raw,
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


__all__ = ['HydrationJsonUnpacker', 'extract_hydration_payload']
