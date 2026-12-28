"""Canonical registry of configured Indonesian kost listing sources."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

ExtractionStrategy = Literal['hydration_json', 'json_ld_dom', 'scoped_dom']


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceSpec:
    source_id: str
    display_name: str
    allowed_domains: frozenset[str]
    start_url: str
    detail_pattern: str
    extraction_strategy: ExtractionStrategy
    page_url: str | None = None  # results page n; None: a single page
    cities: Mapping[str, str] = field(default_factory=dict)  # city -> how this site writes it in ``{city}`` above
    changed_pattern: str | None = None  # on a results page: the path of an ad, then the day it last changed
    bulk_change_days: tuple[str, ...] = ()  # days the site itself touched every ad
    newest_first: bool = False  # results run from new to old, so a row of outdated ads means only older ones follow
    default_area: str | None = None
    min_delay_seconds: float = 2.0
    keep_days: int = 5  # a page this recent is not asked for again; below 7, so a weekly run reads every ad
    multi_room_per_url: bool = False
    production_enabled: bool = True
    risk_flags: tuple[str, ...] = ()


CITIES = ('jakarta-selatan', 'jakarta-pusat', 'jakarta-timur', 'jakarta-barat', 'jakarta-utara')

SOURCE_REGISTRY: dict[str, SourceSpec] = {
    'mamikos': SourceSpec(
        source_id='mamikos',
        display_name='Mamikos',
        allowed_domains=frozenset({'mamikos.com', 'www.mamikos.com'}),
        start_url='https://mamikos.com/kost/kost-kebayoran-baru-jakarta-murah',
        detail_pattern=r'^https://(?:www\.)?mamikos\.com/room/[^?#]+',
        extraction_strategy='hydration_json',
        default_area='Kebayoran Baru',
        min_delay_seconds=3.0,
        multi_room_per_url=True,
        production_enabled=True,
        risk_flags=('first_month_promotions', 'skeleton_card_ui', 'room_type_vs_building_duplicates'),
    ),
    'rukita': SourceSpec(
        source_id='rukita',
        display_name='Rukita',
        allowed_domains=frozenset({'rukita.co', 'www.rukita.co'}),
        start_url='https://www.rukita.co/kost/{city}',
        page_url='https://www.rukita.co/kost/{city}?page={n}',
        cities={city: city for city in CITIES},
        detail_pattern=r'^https://(?:www\.)?rukita\.co/place/[^?#]+',
        extraction_strategy='hydration_json',
        default_area='Jakarta Selatan',
        min_delay_seconds=2.0,
        multi_room_per_url=True,
        production_enabled=True,
        risk_flags=('multi_room_variants_per_building', 'promo_vs_base_rent'),
    ),
    'cove': SourceSpec(
        source_id='cove',
        display_name='Cove',
        allowed_domains=frozenset({'cove.id', 'www.cove.id'}),
        start_url='https://cove.id/',
        detail_pattern=r'^https://(?:www\.)?cove\.id/listings/[^?#]+',
        extraction_strategy='hydration_json',
        default_area='Jakarta Selatan',
        min_delay_seconds=2.0,
        multi_room_per_url=True,
        production_enabled=True,
        risk_flags=('advertised_vs_base_price', 'source_reported_future_availability'),
    ),
    'pinhome': SourceSpec(
        source_id='pinhome',
        display_name='Pinhome',
        allowed_domains=frozenset({'pinhome.id', 'www.pinhome.id'}),
        start_url='https://www.pinhome.id/kost/{city}',
        page_url='https://www.pinhome.id/kost/{city}?page={n}',
        cities={'jakarta-selatan': 'kota-jakarta-selatan-92', 'jakarta-pusat': 'kota-jakarta-pusat-91',
                'jakarta-timur': 'kota-jakarta-timur-93', 'jakarta-barat': 'kota-jakarta-barat-90', 'jakarta-utara': 'kota-jakarta-utara-94'},
        detail_pattern=r'^https://(?:www\.)?pinhome\.id/kost/kamar/[^?#]+',
        changed_pattern=r'"href":\[0,"(/kost/kamar/[^"]+)"\],"id":(?:(?!"href":).)*?"lastModifiedAt":\[0,"(\d{4}-\d\d-\d\d)T',
        bulk_change_days=('2025-06-11',),
        extraction_strategy='json_ld_dom',
        default_area='Kebayoran Baru',
        min_delay_seconds=3.0,
        multi_room_per_url=False,
        production_enabled=True,
        risk_flags=('malformed_coordinate_tokens', 'minimum_rent_commitment', 'monthly_vs_annual'),
    ),
    'infokost': SourceSpec(
        source_id='infokost',
        display_name='Infokost',
        allowed_domains=frozenset({'infokost.id', 'www.infokost.id'}),
        start_url='https://infokost.id/kost/jakarta-selatan',
        detail_pattern=r'^https://(?:www\.)?infokost\.id/listings/[^?#]+',
        extraction_strategy='hydration_json',
        default_area='Jakarta Selatan',
        min_delay_seconds=3.0,
        multi_room_per_url=False,
        production_enabled=True,
        risk_flags=('overlap_with_rukita', 'related_links_are_not_search_result_counts'),
    ),
    'sewakost': SourceSpec(
        source_id='sewakost',
        display_name='SewaKost',
        allowed_domains=frozenset({'sewakost.com', 'www.sewakost.com'}),
        start_url='https://www.sewakost.com/kost/jakarta/{city}/',
        page_url='https://www.sewakost.com/kost/jakarta/{city}/index{n}/',
        cities={city: city for city in CITIES},
        newest_first=True,
        detail_pattern=r'^https://(?:www\.)?sewakost\.com/kost/jakarta/jakarta-[a-z]+/[a-z0-9-]+-\d+/?$',
        extraction_strategy='scoped_dom',
        default_area='Jakarta Selatan',
        min_delay_seconds=10.0,
        keep_days=14,  # slow to read, and an ad stays published for 30 days after it was last seen
        multi_room_per_url=False,
        production_enabled=True,
        risk_flags=('missing_billing_period', 'map_point_outside_advertised_area', 'unverified_vacancy'),
    ),
    'papikost': SourceSpec(
        source_id='papikost',
        display_name='Papikost',
        allowed_domains=frozenset({'papikost.com', 'www.papikost.com'}),
        start_url='https://papikost.com/search?kat=kost',
        detail_pattern=r'^https://(?:www\.)?papikost\.com/(?:kost|listing|detail|properti)/[^?#]+',
        extraction_strategy='scoped_dom',
        default_area='Jakarta Selatan',
        min_delay_seconds=5.0,
        multi_room_per_url=False,
        production_enabled=False,
        risk_flags=('no_verified_focused_jakarta_results',),
    ),
}


def get_source_spec(source_id: str) -> SourceSpec:
    spec = SOURCE_REGISTRY.get(source_id)
    if spec is None:
        raise ValueError(f'no source configured for {source_id!r}')
    return spec
