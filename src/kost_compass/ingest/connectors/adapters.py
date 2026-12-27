"""Concrete source adapters: configurable discovery, HTML parsing and listing rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..connector import Bounds, Get, Page, SchemaDrift
from .html import HtmlDocument, parse_html

ADAPTER_VERSION = 'html-1'
REQUIRED_KEYS = (
    'id', 'source', 'url', 'observed_at', 'title', 'area', 'lat', 'lon', 'precision', 'box',
    'price_idr', 'price_period', 'price_period_stated', 'from_price', 'promo_idr', 'minimum_months',
    'also', 'gender', 'text',
)
_PRICE = re.compile(r'Rp\s*([0-9][0-9.]*(?:,[0-9]+)?)', re.I)
_PERIOD = re.compile(r'(/\s*bulan|per\s+bulan|bulanan|/\s*tahun|per\s+tahun|tahunan)', re.I)
_MINIMUM = re.compile(r'\b(?:min(?:imal|\.)?|minimal\s+sewa|min\.\s*kos)\s*(?:sewa|kontrak)?\s*(\d{1,2})\s*bulan\b', re.I)
_LAT = re.compile(r'["\']?(?:latitude|lat)["\']?\s*[:=]\s*["\']?(-?\d{1,2}(?:\.\d+)?)', re.I)
_LON = re.compile(r'["\']?(?:longitude|lng|lon)["\']?\s*[:=]\s*["\']?(-?\d{1,3}(?:\.\d+)?)', re.I)
_AREA_HINTS = (
    'Kebayoran Baru', 'Kebayoran Lama', 'Cilandak', 'Pasar Minggu', 'Tebet', 'Mampang Prapatan',
    'Pancoran', 'Setiabudi', 'Senayan', 'Blok M', 'Gandaria', 'Bintaro', 'Pondok Indah', 'Cipete',
    'Kemang', 'Tanjung Barat', 'Jagakarsa', 'Pesanggrahan', 'Fatmawati', 'Pejaten', 'Kuningan',
)


@dataclass(frozen=True, slots=True)
class SourceConfig:
    source_id: str
    allowed_domains: frozenset[str]
    start_url: str
    detail_pattern: str
    default_area: str | None = None
    adapter_version: str = ADAPTER_VERSION


SOURCE_CONFIGS: dict[str, SourceConfig] = {
    'mamikos': SourceConfig(
        'mamikos', frozenset({'mamikos.com', 'www.mamikos.com'}),
        'https://mamikos.com/kost/kost-kebayoran-baru-jakarta-murah',
        r'^https://(?:www\.)?mamikos\.com/room/[^?#]+', 'Kebayoran Baru'),
    'pinhome': SourceConfig(
        'pinhome', frozenset({'pinhome.id', 'www.pinhome.id'}),
        'https://www.pinhome.id/kost/kec-kebayoran-baru-1274',
        r'^https://(?:www\.)?pinhome\.id/kost/kamar/[^?#]+', 'Kebayoran Baru'),
    'infokost': SourceConfig(
        'infokost', frozenset({'infokost.id', 'www.infokost.id'}),
        'https://infokost.id/kost/jakarta-selatan',
        r'^https://(?:www\.)?infokost\.id/listings/[^?#]+', 'Jakarta Selatan'),
    'sewakost': SourceConfig(
        'sewakost', frozenset({'sewakost.com', 'www.sewakost.com'}),
        'https://www.sewakost.com/kost/jakarta/jakarta-selatan/',
        r'^https://(?:www\.)?sewakost\.com/kost/jakarta/jakarta-selatan/[a-z0-9-]+-\d+/?$',
        'Jakarta Selatan'),
    'rukita': SourceConfig(
        'rukita', frozenset({'rukita.co', 'www.rukita.co'}),
        'https://www.rukita.co/kost/jakarta-selatan',
        r'^https://(?:www\.)?rukita\.co/place/[^?#]+', 'Jakarta Selatan'),
    'cove': SourceConfig(
        'cove', frozenset({'cove.id', 'www.cove.id'}),
        'https://cove.id/listings',
        r'^https://(?:www\.)?cove\.id/listings/[^?#]+', 'Jakarta Selatan'),
    'papikost': SourceConfig(
        'papikost', frozenset({'papikost.com', 'www.papikost.com'}),
        'https://papikost.com/search?kat=kost',
        r'^https://(?:www\.)?papikost\.com/(?:kost|listing|detail|properti)/[^?#]+', 'Jakarta Selatan'),
}


def _number(raw: str) -> int | None:
    digits = raw.split(',')[0].replace('.', '')
    if not digits.isdigit():
        return None
    value = int(digits)
    return value if value >= 10_000 else None


def _price(text: str) -> tuple[int | None, str, str, bool]:
    for match in _PRICE.finditer(text):
        amount = _number(match.group(1))
        if amount is None:
            continue
        window = text[max(0, match.start() - 80):match.end() + 80]
        period_match = _PERIOD.search(window)
        period = 'year' if period_match and 'tahun' in period_match.group(1).lower() else 'month'
        return amount, match.group(0), period, period_match is not None
    return None, '', 'month', False


def _coordinates(text: str) -> tuple[float | None, float | None]:
    lat_match, lon_match = _LAT.search(text), _LON.search(text)
    if not lat_match or not lon_match:
        return None, None
    lat, lon = float(lat_match.group(1)), float(lon_match.group(1))
    if -11.5 <= lat <= 6.5 and 94.0 <= lon <= 141.5:
        return lat, lon
    return None, None


def _area(text: str, default: str | None) -> str | None:
    lowered = text.casefold()
    for hint in _AREA_HINTS:
        if hint.casefold() in lowered:
            return hint
    return default


def _gender(text: str) -> str | None:
    lowered = text.casefold()
    if re.search(r'\bputri\b|\bperempuan\b|\bwanita\b', lowered):
        return 'putri'
    if re.search(r'\bputra\b|\blaki-laki\b|\bpria\b', lowered):
        return 'putra'
    if re.search(r'\bcampur\b', lowered):
        return 'campur'
    return None


def _row_id(source_id: str, url: str) -> str:
    digest = hashlib.sha256(f'{source_id}\0{url}'.encode('utf-8')).hexdigest()[:12]
    return f'{source_id}-{digest}'


def parse_html_listing(payload: bytes, config: SourceConfig, *, url: str,
                       observed_at: str | None = None) -> dict[str, Any] | None:
    """Extract one standard listing row from a detail page."""
    document = parse_html(payload)
    combined = '\n'.join(part for part in (document.page_title, document.description, document.visible_text) if part)
    if not combined.strip() and not document.links:
        return None
    amount, box, period, stated = _price(combined)
    from_price = bool(re.search(r'\bmulai\b|\bstart(?:ing)?\b',
                                combined[max(0, (combined.find(box) if box else 0) - 80):
                                        (combined.find(box) if box else 0) + len(box) + 80], re.I))
    lat, lon = _coordinates(combined)
    minimum_match = _MINIMUM.search(combined)
    title = document.page_title or document.title or urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]
    text = combined
    if len(text) > 20_000:
        text = text[:20_000]
    stamp = observed_at or datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    return {
        'id': _row_id(config.source_id, url),
        'source': config.source_id,
        'url': url,
        'observed_at': stamp,
        'title': title,
        'area': _area(combined, config.default_area),
        'lat': lat,
        'lon': lon,
        'precision': 'property' if lat is not None and lon is not None else 'unknown',
        'box': box,
        'price_idr': amount,
        'price_period': period,
        'price_period_stated': stated,
        'from_price': from_price,
        'promo_idr': None,
        'minimum_months': int(minimum_match.group(1)) if minimum_match else None,
        'also': [],
        'gender': _gender(combined),
        'text': text,
    }


def parse_html_capture(source_id: str, url: str, fetched_at: str, payload: bytes) -> dict[str, Any] | None:
    config = SOURCE_CONFIGS.get(source_id)
    if config is None:
        raise ValueError(f'no source adapter configured for {source_id!r}')
    if not re.match(config.detail_pattern, url):
        return None
    return parse_html_listing(payload, config, url=url, observed_at=fetched_at)


class GenericHtmlConnector:
    """Discover detail links on a source start page and parse HTML detail pages."""

    def __init__(self, config: SourceConfig):
        self.config = config
        self.source_id = config.source_id
        self.allowed_domains = config.allowed_domains
        self._pattern = re.compile(config.detail_pattern)
        self._current_url: str | None = None
        self._current_observed_at: str | None = None
        self.checkpoint_cursor: str | None = None

    def discover(self, cursor: str | None, bounds: Bounds, get: Get) -> Page:
        page_url = cursor or self.config.start_url
        body = get(page_url)
        try:
            document: HtmlDocument = parse_html(body)
        except ValueError as error:
            raise SchemaDrift(str(error)) from None
        references: list[str] = []
        seen: set[str] = set()
        for href in document.links:
            absolute = urljoin(page_url, href.strip())
            if self._pattern.match(absolute) and absolute not in seen:
                seen.add(absolute)
                references.append(absolute)
        return Page(tuple(references), None)

    def fetch(self, reference: str, get: Get) -> bytes:
        self._current_url = reference
        self._current_observed_at = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
        return get(reference)

    def parse(self, payload: bytes) -> tuple[dict[str, Any], ...]:
        if self._current_url is None:
            raise SchemaDrift('parse called before fetch')
        row = parse_html_listing(payload, self.config, url=self._current_url,
                                 observed_at=self._current_observed_at)
        if row is None:
            raise SchemaDrift('detail page contained no listing data')
        return (row,)

    def validate(self, record: Any) -> list[str]:
        if not isinstance(record, dict):
            return ['record must be an object']
        return [f'missing field: {name}' for name in REQUIRED_KEYS if name not in record]

    def checkpoint(self, cursor: str | None) -> None:
        self.checkpoint_cursor = cursor


def adapter_for(source_id: str) -> GenericHtmlConnector:
    config = SOURCE_CONFIGS.get(source_id)
    if config is None:
        raise ValueError(f'no source adapter configured for {source_id!r}')
    return GenericHtmlConnector(config)
