"""Scoped DOM unpacker (SewaKost & fallback) plus shared stdlib HTML extraction helpers."""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import json
import re
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from ...redact import redact
from ..protocol import ExtractionStrategyName, PayloadFormat, UnpackedCapture

_SPACE = re.compile(r'\s+')
_STRICT_FLOAT = re.compile(r'^-?\d+(?:\.\d+)?$')
_VOID_TAGS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
    'meta', 'param', 'source', 'track', 'wbr',
})
_BLOCK_TAGS = frozenset({
    'br', 'p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'section',
    'article', 'header', 'footer', 'dt', 'dd',
})
_SKIP_VISIBLE = frozenset({'script', 'style', 'noscript', 'svg', 'template'})

_PRICE_WIDGET_RE = re.compile(
    r'(?:^|[\s_-])(?:price|harga|tarif|biaya[-_]?sewa|rent[-_]?price|offer[-_]?price|monthly[-_]?price)(?:$|[\s_-])',
    re.I,
)
_PROMO_WIDGET_RE = re.compile(
    r'(?:^|[\s_-])(?:promo|discount|diskon|first[-_]?month|special[-_]?price)(?:$|[\s_-])',
    re.I,
)
_DESC_CONTAINER_RE = re.compile(
    r'(?:^|[\s_-])(?:description|deskripsi|owner[-_]?desc|owner[-_]?note|catatan|tentang|about|detail[-_]?desc)(?:$|[\s_-])',
    re.I,
)
_SPEC_CONTAINER_RE = re.compile(
    r'(?:^|[\s_-])(?:spec|specs|specification|spesifikasi|detail[-_]?list|info[-_]?table|facility[-_]?list|attributes)(?:$|[\s_-])',
    re.I,
)

_MAP_AT_RE = re.compile(r'@([^\s,/?#&]+),([^\s,/?#&]+)')
_SCRIPT_LAT_RE = re.compile(r'["\']?(?:latitude|lat)["\']?\s*[:=]\s*["\']?([^"\'\s,}\]]+)', re.I)
_SCRIPT_LON_RE = re.compile(r'["\']?(?:longitude|lng|lon)["\']?\s*[:=]\s*["\']?([^"\'\s,}\]]+)', re.I)
_MD_HEADING_RE = re.compile(r'^\s*#\s+(.+)$', re.M)


def normalize_whitespace(text: str) -> str:
    return _SPACE.sub(' ', text).strip()


def redact_free_text(text: str | None) -> str | None:
    """Apply PII redaction to free-text descriptions while keeping None/blank clean."""
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    return redact(cleaned).text


def is_valid_float_token(token: str | None) -> bool:
    if token is None:
        return False
    return bool(_STRICT_FLOAT.match(token.strip()))


def parse_map_url_tokens(raw_url: str) -> dict[str, str] | None:
    """Extract raw lat/lon tokens verbatim from Google Maps or OpenStreetMap URLs."""
    if not raw_url:
        return None
    lowered = raw_url.lower()
    if not any(host in lowered for host in ('google.com/maps', 'maps.google', 'openstreetmap.org', 'maps.app')):
        return None
    parts = urlsplit(raw_url)
    query = parse_qs(parts.query)
    for key in ('q', 'll', 'center', 'sll'):
        values = query.get(key)
        if values and ',' in values[0]:
            lat_tok, lon_tok = values[0].split(',', 1)
            lat_tok = lat_tok.strip()
            lon_tok = lon_tok.strip()
            if lat_tok and lon_tok:
                return {'lat_token': lat_tok, 'lon_token': lon_tok}
    if 'mlat' in query and 'mlon' in query:
        lat_tok = query['mlat'][0].strip()
        lon_tok = query['mlon'][0].strip()
        if lat_tok and lon_tok:
            return {'lat_token': lat_tok, 'lon_token': lon_tok}
    at_match = _MAP_AT_RE.search(raw_url)
    if at_match:
        return {'lat_token': at_match.group(1).strip(), 'lon_token': at_match.group(2).strip()}
    return None


@dataclass(frozen=True, slots=True)
class ScriptBlock:
    attrs: dict[str, str]
    content: str


class ScopedHtmlParser(HTMLParser):
    """Single-pass HTML parser that preserves scripts and keeps price widgets separate from descriptions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.canonical_url: str | None = None
        self.scripts: list[ScriptBlock] = []
        self.price_boxes: list[str] = []
        self.promo_boxes: list[str] = []
        self.descriptions: list[str] = []
        self.spec_items: list[dict[str, str]] = []
        self.map_pin_raw: dict[str, str] | None = None

        self._title_parts: list[str] = []
        self._in_title = False
        self._in_script = False
        self._script_attrs: dict[str, str] = {}
        self._script_parts: list[str] = []
        self._skip_depth = 0

        # Active scoped element capture stack: list of (tag, role, buffer, is_spec_container)
        # role in {'price', 'promo', 'description', 'other'}
        self._stack: list[tuple[str, str, list[str] | None, bool]] = []

        # Spec extraction state: <dl> and <table>
        self._in_dt = False
        self._dt_parts: list[str] = []
        self._last_dt: str | None = None
        self._in_dd = False
        self._dd_parts: list[str] = []

        self._in_tr = False
        self._tr_cells: list[str] = []
        self._in_cell = False
        self._cell_parts: list[str] = []

        self._in_spec_container_depth = 0
        self._in_spec_li = False
        self._spec_li_parts: list[str] = []

    def _active_roles(self) -> set[str]:
        return {role for _, role, _, _ in self._stack if role != 'other'}

    def _classify_role(self, attrs: dict[str, str], active_roles: set[str]) -> str:
        tokens = ' '.join(
            attrs.get(name, '')
            for name in ('id', 'class', 'data-testid', 'data-role', 'itemprop')
        ).strip()
        if not tokens:
            return 'other'
        # Promo widgets take priority over generic price class names (e.g. "price promo-price").
        if _PROMO_WIDGET_RE.search(tokens) and 'description' not in active_roles:
            return 'promo'
        if _PRICE_WIDGET_RE.search(tokens) and 'description' not in active_roles and 'promo' not in active_roles:
            return 'price'
        if _DESC_CONTAINER_RE.search(tokens) and 'price' not in active_roles and 'promo' not in active_roles:
            return 'description'
        return 'other'

    def _maybe_extract_map_pin(self, attrs: dict[str, str]) -> None:
        if self.map_pin_raw is not None:
            return
        lat_raw = attrs.get('data-lat') or attrs.get('data-latitude')
        lon_raw = attrs.get('data-lng') or attrs.get('data-lon') or attrs.get('data-longitude')
        if lat_raw is not None and lon_raw is not None and lat_raw.strip() and lon_raw.strip():
            self.map_pin_raw = {'lat_token': lat_raw.strip(), 'lon_token': lon_raw.strip()}
            return
        for url_attr in ('src', 'href', 'data-map-url'):
            candidate = attrs.get(url_attr, '').strip()
            if candidate:
                found = parse_map_url_tokens(candidate)
                if found is not None:
                    self.map_pin_raw = found
                    return

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs = {k.lower(): (v or '') for k, v in attrs_list}

        if tag == 'script':
            self._in_script = True
            self._script_attrs = attrs
            self._script_parts = []
            return

        if tag in _SKIP_VISIBLE:
            self._skip_depth += 1
            return

        self._maybe_extract_map_pin(attrs)

        if tag == 'meta':
            key = (attrs.get('property') or attrs.get('name') or '').strip().lower()
            content = attrs.get('content', '').strip()
            if key and content and key not in self.meta:
                self.meta[key] = content
            return

        if tag == 'link':
            rel = attrs.get('rel', '').lower().split()
            href = attrs.get('href', '').strip()
            if 'canonical' in rel and href and not self.canonical_url:
                self.canonical_url = href
            return

        if tag == 'title':
            self._in_title = True

        if tag in _VOID_TAGS:
            return

        active_roles = self._active_roles()
        role = self._classify_role(attrs, active_roles)
        buf: list[str] | None = [] if role in ('price', 'promo', 'description') and role not in active_roles else None

        # Spec list/table tracking
        spec_tokens = ' '.join(attrs.get(k, '') for k in ('id', 'class', 'data-testid'))
        is_spec = bool(_SPEC_CONTAINER_RE.search(spec_tokens))
        if is_spec:
            self._in_spec_container_depth += 1

        self._stack.append((tag, role, buf, is_spec))

        if tag == 'dt':
            self._in_dt = True
            self._dt_parts = []
        elif tag == 'dd':
            self._in_dd = True
            self._dd_parts = []
        elif tag == 'tr':
            self._in_tr = True
            self._tr_cells = []
        elif tag in ('th', 'td') and self._in_tr:
            self._in_cell = True
            self._cell_parts = []
        elif tag == 'li' and self._in_spec_container_depth > 0:
            self._in_spec_li = True
            self._spec_li_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == 'script' and self._in_script:
            self._in_script = False
            self.scripts.append(ScriptBlock(attrs=self._script_attrs, content=''.join(self._script_parts)))
            self._script_attrs = {}
            self._script_parts = []
            return

        if tag in _SKIP_VISIBLE and self._skip_depth:
            self._skip_depth -= 1
            return

        if tag == 'title':
            self._in_title = False

        if tag in _VOID_TAGS:
            return

        if tag == 'dt' and self._in_dt:
            self._in_dt = False
            self._last_dt = normalize_whitespace(' '.join(self._dt_parts))
        elif tag == 'dd' and self._in_dd:
            self._in_dd = False
            value = normalize_whitespace(' '.join(self._dd_parts))
            if self._last_dt and value:
                self.spec_items.append({'label': self._last_dt, 'value': value})
            self._last_dt = None
        elif tag in ('th', 'td') and self._in_cell:
            self._in_cell = False
            self._tr_cells.append(normalize_whitespace(' '.join(self._cell_parts)))
        elif tag == 'tr' and self._in_tr:
            self._in_tr = False
            if len(self._tr_cells) == 2 and self._tr_cells[0] and self._tr_cells[1]:
                self.spec_items.append({'label': self._tr_cells[0], 'value': self._tr_cells[1]})
            self._tr_cells = []
        elif tag == 'li' and self._in_spec_li:
            self._in_spec_li = False
            raw_item = normalize_whitespace(' '.join(self._spec_li_parts))
            if ':' in raw_item:
                label, value = raw_item.split(':', 1)
                label, value = label.strip(), value.strip()
                if label and value:
                    self.spec_items.append({'label': label, 'value': value})

        if self._stack:
            # Pop matching tag (tolerant to minor unclosed tags)
            for idx in range(len(self._stack) - 1, -1, -1):
                if self._stack[idx][0] == tag:
                    _, role, buf, is_spec = self._stack.pop(idx)
                    if is_spec:
                        self._in_spec_container_depth = max(0, self._in_spec_container_depth - 1)
                    if buf is not None:
                        text = normalize_whitespace(' '.join(buf))
                        if text:
                            if role == 'price':
                                self.price_boxes.append(text)
                            elif role == 'promo':
                                self.promo_boxes.append(text)
                            elif role == 'description':
                                self.descriptions.append(text)
                    break

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._script_parts.append(data)
            return
        if self._skip_depth:
            return
        if self._in_title:
            self._title_parts.append(data)
            return
        stripped = data.strip()
        if not stripped:
            return

        if self._in_dt:
            self._dt_parts.append(stripped)
        if self._in_dd:
            self._dd_parts.append(stripped)
        if self._in_cell:
            self._cell_parts.append(stripped)
        if self._in_spec_li:
            self._spec_li_parts.append(stripped)

        # Route text exclusively to the innermost active scoped buffer so price widgets
        # and description blocks never leak into each other.
        for _, _, buf, _ in reversed(self._stack):
            if buf is not None:
                buf.append(stripped)
                break

    @property
    def title(self) -> str:
        return normalize_whitespace(' '.join(self._title_parts))

    @property
    def page_title(self) -> str:
        return str(self.meta.get('og:title') or self.title).strip()

    @property
    def og_description(self) -> str | None:
        raw = str(self.meta.get('og:description') or self.meta.get('description') or '').strip()
        return raw or None

    def extract_script_map_pin(self) -> dict[str, str] | None:
        for script in self.scripts:
            script_type = script.attrs.get('type', '').lower()
            if 'ld+json' in script_type:
                continue
            lat_m = _SCRIPT_LAT_RE.search(script.content)
            lon_m = _SCRIPT_LON_RE.search(script.content)
            if lat_m and lon_m:
                return {'lat_token': lat_m.group(1).strip(), 'lon_token': lon_m.group(1).strip()}
        return None


def parse_scoped_html(payload: bytes | str) -> ScopedHtmlParser:
    text = payload.decode('utf-8', errors='replace') if isinstance(payload, bytes) else payload
    parser = ScopedHtmlParser()
    parser.feed(text)
    parser.close()
    return parser


def build_page_meta(parser: ScopedHtmlParser, url: str) -> dict[str, Any]:
    canonical = urljoin(url, parser.canonical_url) if parser.canonical_url else (
        parser.meta.get('og:url') or url
    )
    return {
        'title': parser.page_title or None,
        'canonical_url': canonical,
        'og_description': redact_free_text(parser.og_description),
    }


def extract_markdown_title(markdown_text: str) -> str | None:
    match = _MD_HEADING_RE.search(markdown_text)
    return match.group(1).strip() if match else None


class ScopedDomUnpacker:
    """Scoped DOM unpacker for SewaKost and fallback server-rendered sites.

    Strictly separates ``dom_blocks.price_box_raw`` from ``dom_blocks.description_raw``
    so free-text numbers in owner descriptions never bleed into the structured price box.
    """

    unpacker_name: str = 'scoped_dom'
    unpacker_version: str = 'scoped-dom-1'

    def __init__(self, source_id: str = 'sewakost') -> None:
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
                'markdown_payload_no_dom_structure',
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
                extraction_strategy='scoped_dom',
                extracted_json=extracted,
                has_structured_price_box=False,
                has_coordinate_tokens=False,
                parse_warnings=tuple(warnings),
            )

        if payload_format == 'provider_json':
            return self._unpack_provider_json(payload, url=url, discovery_context=discovery_context)

        parser = parse_scoped_html(payload)
        price_box_raw = parser.price_boxes[0] if parser.price_boxes else None
        promo_box_raw = parser.promo_boxes[0] if parser.promo_boxes else None
        map_pin_raw = parser.map_pin_raw or parser.extract_script_map_pin()
        description_joined = '\n'.join(parser.descriptions) if parser.descriptions else None
        description_redacted = redact_free_text(description_joined)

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
            'hydration': None,
            'json_ld': [],
            'dom_blocks': {
                'price_box_raw': price_box_raw,
                'promo_box_raw': promo_box_raw,
                'spec_items': parser.spec_items,
                'map_pin_raw': map_pin_raw,
                'description_raw': description_redacted,
            },
            'discovery_context': discovery_context,
        }
        return UnpackedCapture(
            unpacker_name=self.unpacker_name,
            unpacker_version=self.unpacker_version,
            extraction_strategy='scoped_dom',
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
            data = json.loads(payload.decode('utf-8', errors='replace'))
        except ValueError:
            warnings.append('invalid_provider_json')
            data = {}
        if not isinstance(data, dict):
            data = {}
        price_raw = data.get('price_box_raw') or data.get('price')
        promo_raw = data.get('promo_box_raw') or data.get('promo_price')
        lat_raw = data.get('latitude') if data.get('latitude') is not None else data.get('lat')
        lon_raw = data.get('longitude') if data.get('longitude') is not None else (
            data.get('lng') if data.get('lng') is not None else data.get('lon')
        )
        map_pin = (
            {'lat_token': str(lat_raw).strip(), 'lon_token': str(lon_raw).strip()}
            if lat_raw is not None and lon_raw is not None and str(lat_raw).strip() and str(lon_raw).strip()
            else None
        )
        has_price = price_raw is not None and str(price_raw).strip() != ''
        has_coords = map_pin is not None
        if not has_price:
            warnings.append('missing_structured_price_box')
        if not has_coords:
            warnings.append('missing_coordinate_tokens')
        extracted = {
            'page_meta': {
                'title': data.get('title'),
                'canonical_url': data.get('canonical_url') or data.get('url') or url,
                'og_description': None,
            },
            'hydration': None,
            'json_ld': [],
            'dom_blocks': {
                'price_box_raw': str(price_raw) if has_price else None,
                'promo_box_raw': str(promo_raw) if promo_raw is not None and str(promo_raw).strip() else None,
                'spec_items': data.get('spec_items') if isinstance(data.get('spec_items'), list) else [],
                'map_pin_raw': map_pin,
                'description_raw': redact_free_text(
                    str(data['description']) if data.get('description') is not None else None
                ),
            },
            'discovery_context': discovery_context,
        }
        strategy: ExtractionStrategyName = 'provider_structured'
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
    'ScopedDomUnpacker',
    'ScopedHtmlParser',
    'ScriptBlock',
    'build_page_meta',
    'extract_markdown_title',
    'is_valid_float_token',
    'normalize_whitespace',
    'parse_map_url_tokens',
    'parse_scoped_html',
    'redact_free_text',
]
