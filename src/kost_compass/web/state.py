"""Where the app's offers and base scenario come from, and how page parameters change them.

Changes live in the URL. They build a new ``Scenario``; stored offers are never touched.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..contracts import (
    CONTRACT_VERSION, AssumptionField, ContractError, DataKind, FieldError, OfferBundle, Scenario, Store,
    read_offers, read_scenario,
)
from ..ingest.listings import DESTINATIONS, SOURCES, read_listings
from ..store import open_store

LOCAL_STORE = Path('var/private/kost.sqlite')
LISTINGS = Path('var/private/listings.jsonl')
ELECTRICITY = 250_000  # shared starting estimate where an ad gives no amount; the renter can change it
_DEMO = Path('examples/demo')

# Page parameter -> scenario key, for the numbers. An empty value switches a limit off.
_LIMITS = {
    'anggaran': 'recurring_budget_idr',
    'uang_awal': 'move_in_limit_idr',
    'menit': 'max_roundtrip_minutes',
    'kontrak': 'max_commitment_months',
    'umur': 'max_evidence_age_days',
}
_REQUIRED = {'bulan': 'stay_months', 'hari': 'office_days_per_month'}
_CHOICES = {'moda': 'mode', 'tujuan': 'objective'}
OVERRIDE = 'u.'  # u.<charge category>.<offer id> = rupiah per month
# Plain digits, or dots that separate whole thousands. ``1.5`` is refused, never read as 15.
_NUMBER = re.compile(r'[0-9]+|[1-9][0-9]{0,2}(?:\.[0-9]{3})+')
FILTERS = ('penghuni', 'area', 'sumber', 'cari')
SCENARIO_KEYS = (*_LIMITS, *_REQUIRED, *_CHOICES, 'wajib', 'tersedia', 'tempat', 'listrik', *FILTERS)


def is_state_key(key: str) -> bool:
    return key in SCENARIO_KEYS or key.startswith(OVERRIDE)


def _demo_dir() -> Path:
    for root in (Path(__file__).resolve().parents[3], Path.cwd()):
        if (root / _DEMO / 'offers.jsonl').is_file():
            return root / _DEMO
    raise FileNotFoundError(f'demo files not found; run from a checkout that has {_DEMO.as_posix()}')


@dataclass
class AppState:
    store: Store
    offline: bool
    demo_scenario: Scenario | None
    listings: tuple[OfferBundle, ...] | None = None  # collected ads, read once
    leaders: dict = field(default_factory=dict)  # moving the office-days control must not recompute these

    @property
    def offers(self) -> tuple[OfferBundle, ...]:
        return self.listings if self.listings is not None else self.store.list_offers()

    @property
    def data_kind(self) -> DataKind:
        offers = self.offers
        if offers:
            return offers[0].data_kind
        return DataKind.SYNTHETIC if self.offline else DataKind.REAL

    def base_scenario(self, offers: Sequence[OfferBundle], params: Mapping[str, str] | None = None) -> Scenario:
        if self.demo_scenario is not None:
            return self.demo_scenario
        if self.listings is not None:
            return _listing_scenario(params or {})
        destination = next((r.destination_id for o in offers for r in o.routes), 'tujuan')
        return Scenario.from_dict({
            'contract_version': CONTRACT_VERSION, 'scenario_id': 'lokal', 'version': 1,
            'data_kind': self.data_kind, 'as_of': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            'stay_months': 6, 'office_days_per_month': 20,
            'destination': {'destination_id': destination, 'label': 'Tujuan', 'location': None},
            'mode': 'mixed', 'recurring_budget_idr': None, 'move_in_limit_idr': None,
            'max_roundtrip_minutes': None,
        })


def _listing_scenario(params: Mapping[str, str]) -> Scenario:
    """Travel counts only once the renter names a place; many have none."""
    key = params.get('tempat', '')
    place = {'destination_id': 'tanpa-tujuan', 'label': 'Tanpa tujuan rutin', 'location': None}
    if key in DESTINATIONS:
        label, lat, lon = DESTINATIONS[key]
        place = {'destination_id': key, 'label': label, 'location': {
            'location_id': f'tujuan-{key}', 'lat': lat, 'lon': lon, 'precision': 'address', 'source': 'titik acuan'}}
    # Whole hours, so the same question gives the same scenario and its cached answers hold.
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()
    try:
        electricity = _whole('listrik', params['listrik']) if params.get('listrik', '').strip() else ELECTRICITY
    except ContractError:
        electricity = ELECTRICITY
    return Scenario.from_dict({
        'contract_version': CONTRACT_VERSION, 'scenario_id': 'iklan', 'version': 1, 'data_kind': DataKind.REAL,
        'as_of': now, 'stay_months': 6, 'office_days_per_month': 20 if key in DESTINATIONS else 0,
        'destination': place,
        'mode': 'ride_hailing', 'recurring_budget_idr': None, 'move_in_limit_idr': None, 'max_roundtrip_minutes': None,
        'required_charges': ['rent', 'electricity', 'deposit'],
        'assumptions': [{'assumption_id': 'listrik-bersama', 'offer_id': None, 'field': AssumptionField.CHARGE_AMOUNT,
                         'key': 'electricity', 'value': electricity, 'created_at': now,
                         'note': 'perkiraan listrik untuk iklan tanpa jumlah'}],
    })


def filtered(offers: Sequence[OfferBundle], params: Mapping[str, str]) -> tuple[OfferBundle, ...]:
    """Offers in the chosen area and source whose name contains every search word."""
    area, source = params.get('area', ''), params.get('sumber', '')
    words = params.get('cari', '').casefold().split()
    # An ad that names no one stays visible; only houses for the other gender go.
    closed = {'perempuan': 'Kost putra', 'laki-laki': 'Kost putri'}.get(params.get('penghuni', ''))
    return tuple(o for o in offers
                 if not (closed and o.room_type and o.room_type.room_label.startswith(closed))
                 and (not area or (o.property and o.property.area == area))
                 and (not source or any(s.source_id == source for s in o.observations))
                 and all(w in (o.property.display_name if o.property else o.offer_id).casefold() for w in words))


def filter_choices(offers: Sequence[OfferBundle]) -> dict[str, dict[str, str]]:
    areas = sorted({o.property.area for o in offers if o.property and o.property.area})
    used = {s.source_id for o in offers for s in o.observations}
    return {'penghuni': {'perempuan': 'Perempuan', 'laki-laki': 'Laki-laki'}, 'area': {a: a for a in areas}, 'sumber': {k: v for k, v in SOURCES.items() if k in used},
            'tempat': {k: v[0] for k, v in DESTINATIONS.items()}}


def load_state(offline: bool, store: Store | None = None, listings: Path | None = None) -> AppState:
    if listings is not None:
        return AppState(store if store is not None else open_store(), offline, None, read_listings(listings))
    scenario = None
    if offline:
        demo = _demo_dir()
        scenario = read_scenario(demo / 'office20.json')
        if store is None:
            store = open_store()
            for bundle in read_offers(demo / 'offers.jsonl'):
                store.record_sighting(bundle)
    return AppState(store if store is not None else open_store(LOCAL_STORE), offline, scenario)


def _whole(key: str, text: str) -> int:
    number = text.strip().removeprefix('Rp').strip()
    digits = number.replace('.', '')
    if not (_NUMBER.fullmatch(number) and len(digits) <= 12):
        raise ContractError([FieldError(key, 'invalid_number', 'must be a whole number')])
    return int(digits)


def with_assumptions(data: dict[str, Any], assumptions: Iterable[Mapping[str, Any]]) -> None:
    """Add each assumption to scenario JSON, replacing one that sets the same value."""
    for item in assumptions:
        target = (item['offer_id'], item['field'], item['key'])
        data['assumptions'] = [a for a in data['assumptions']
                               if (a['offer_id'], a['field'], a['key']) != target
                               and a['assumption_id'] != item['assumption_id']]
        data['assumptions'].append(dict(item))


def scenario_from_params(base: Scenario, params: Sequence[tuple[str, str]]) -> Scenario:
    """``params`` are the page's query pairs; a repeated key keeps every ``wajib`` and the last of others."""
    data = base.to_dict()
    last = dict(params)
    for key, name in _LIMITS.items():
        if key in last:
            data[name] = _whole(key, last[key]) if last[key].strip() else None
    for key, name in _REQUIRED.items():
        if last.get(key, '').strip():
            data[name] = _whole(key, last[key])
    for key, name in _CHOICES.items():
        if last.get(key):
            data[name] = last[key]
    if 'wajib' in last:
        data['must_have'] = list(dict.fromkeys(v for k, v in params if k == 'wajib' and v))
    if 'tersedia' in last:
        data['require_advertised_available'] = last['tersedia'] == '1'
    overrides = []
    for key, value in last.items():
        if key.startswith(OVERRIDE) and value.strip():
            _, category, offer_id = (*key.split('.', 2), '', '')[:3]
            overrides.append({
                'assumption_id': f'ui-{category}-{offer_id}', 'offer_id': offer_id,
                'field': AssumptionField.CHARGE_AMOUNT.value, 'key': category, 'value': _whole(key, value),
                'created_at': data['as_of'], 'note': 'Perkiraan Anda di aplikasi',
            })
    with_assumptions(data, overrides)
    return Scenario.from_dict(data)
