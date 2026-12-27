"""Records to compare, the blocks that pair them, and the features of a pair.

A record is one observation. Nothing here changes or drops an input bundle.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations
import math
import re
import unicodedata

from ..contracts import (
    ChargeCategory, ContractError, CoordinatePrecision, FieldError, Location, Observation, OfferBundle,
)
from ..geo import haversine_km

# Words that name the kind of place, not this place. "putra" and "putri" stay: they separate buildings.
_GENERIC_NAME = frozenset({'kost', 'kos', 'kosan', 'kostan', 'indekos', 'indekost', 'rumah'})
_GENERIC_ROOM = frozenset({'kamar', 'tipe', 'type'})
# The importer's placeholder for a listing without a name (ingest/importer/build.py).
_UNNAMED = 'tanpa nama'
_PRECISE = (CoordinatePrecision.PROPERTY, CoordinatePrecision.ADDRESS)
_CELL_DEGREES = 0.002  # about 220 m near the equator


def _tokens(text: str, generic: frozenset[str] = frozenset()) -> frozenset[str]:
    plain = unicodedata.normalize('NFKD', text.casefold())
    plain = ''.join(c for c in plain if not unicodedata.combining(c))
    return frozenset(re.findall(r'[^\W_]+', plain)) - generic


@dataclass(frozen=True, slots=True)
class ResolutionRecord:
    """What matching knows about one observation. Empty sets and None mean unknown."""

    observation: Observation
    source_key: tuple[str, str]
    property_id: str | None
    room_type_id: str | None
    name: frozenset[str]
    area: frozenset[str]
    room_label: frozenset[str]
    location: Location | None
    facilities: tuple[tuple[str, bool], ...]
    capacity: int | None
    rent_idr: int | None

    @property
    def observation_id(self) -> str:
        return self.observation.observation_id

    @property
    def precise_location(self) -> Location | None:
        place = self.location
        if place is None or place.lat is None or place.precision not in _PRECISE:
            return None
        return place


def _record(bundle: OfferBundle, observation: Observation) -> ResolutionRecord:
    prop, room, offer = bundle.property, bundle.room_type, bundle.offer
    name = prop.display_name if prop else ''
    # An older observation in a bundle does not carry the current price.
    rents = [c.amount_idr for c in offer.charges if c.category == ChargeCategory.RENT and c.from_month == 1]
    return ResolutionRecord(
        observation=observation,
        source_key=(observation.source_id, offer.source_offer_key),
        property_id=prop.property_id if prop else None,
        room_type_id=room.room_type_id if room else None,
        name=frozenset() if name.casefold().startswith(_UNNAMED) else _tokens(name, _GENERIC_NAME),
        area=_tokens(prop.area) if prop and prop.area else frozenset(),
        room_label=_tokens(room.room_label, _GENERIC_ROOM) if room else frozenset(),
        location=bundle.location,
        facilities=tuple((f.facility.value, f.present) for f in room.facilities if f.present is not None)
        if room else (),
        capacity=room.capacity if room else None,
        rent_idr=rents[0] if rents and observation.observation_id == offer.observation_id else None,
    )


def build_records(bundles: Iterable[OfferBundle]) -> dict[str, ResolutionRecord]:
    """One record per observation ID, taken from the bundle where that observation is current.

    Accepts several versions of one offer, such as ``Store.offer_history``.
    Synthetic and real data are never matched with each other.
    """
    records: dict[str, ResolutionRecord] = {}
    current: set[str] = set()
    kinds = set()
    for bundle in bundles:
        kinds.add(bundle.data_kind)
        for observation in bundle.observations:
            key = observation.observation_id
            is_current = key == bundle.offer.observation_id
            if key not in records or (is_current and key not in current):
                records[key] = _record(bundle, observation)
            if is_current:
                current.add(key)
    if len(kinds) > 1:
        raise ContractError([FieldError('data_kind', 'mixed_data_kinds',
                                        'synthetic and real records cannot be matched together')])
    return records


def _cell(place: Location) -> tuple[int, int]:
    return math.floor(place.lat / _CELL_DEGREES), math.floor(place.lon / _CELL_DEGREES)


def candidate_pairs(records: dict[str, ResolutionRecord]) -> dict[tuple[str, str], tuple[str, ...]]:
    """Pairs worth comparing, each with the names of the blocks that found it.

    Pair IDs are ordered as ``ResolutionEdge`` requires, and the result is sorted.
    """
    blocks: dict[tuple, list[str]] = {}
    cells: dict[tuple[int, int], list[str]] = {}
    for key, record in records.items():
        keys: list[tuple] = [('source_key', record.source_key),
                             ('content', record.observation.content_digest)]
        if record.observation.canonical_url:
            keys.append(('canonical_url', record.observation.canonical_url))
        if record.property_id:
            keys.append(('property_id', record.property_id))
        if record.room_type_id:
            keys.append(('room_type_id', record.room_type_id))
        if record.name:
            keys.append(('name', record.name))
            keys.extend(('name_area', token, record.area) for token in record.name if record.area)
        for block in keys:
            blocks.setdefault(block, []).append(key)
        if record.precise_location:
            cells.setdefault(_cell(record.precise_location), []).append(key)

    found: dict[tuple[str, str], set[str]] = {}

    def add(left: str, right: str, block: str) -> None:
        found.setdefault((left, right) if left < right else (right, left), set()).add(block)

    for block, members in blocks.items():
        for left, right in combinations(members, 2):
            add(left, right, block[0])
    for (row, column), members in cells.items():
        for left, right in combinations(members, 2):
            add(left, right, 'spatial')
        # Half of the eight neighbours, so each pair of cells is visited once.
        for down, across in ((0, 1), (1, -1), (1, 0), (1, 1)):
            for right in cells.get((row + down, column + across), ()):
                for left in members:
                    add(left, right, 'spatial')
    return {pair: tuple(sorted(found[pair])) for pair in sorted(found)}


def _similarity(left: frozenset[str], right: frozenset[str]) -> float | None:
    return len(left & right) / len(left | right) if left and right else None


def pair_features(left: ResolutionRecord, right: ResolutionRecord) -> dict[str, str | bool | int | float]:
    """Comparable facts about two records. A feature that cannot be known is left out."""
    features: dict[str, str | bool | int | float] = {
        'same_source': left.observation.source_id == right.observation.source_id,
        'same_source_key': left.source_key == right.source_key,
        'same_content': left.observation.content_digest == right.observation.content_digest,
    }
    for name, a, b in (('same_url', left.observation.canonical_url, right.observation.canonical_url),
                       ('same_property_id', left.property_id, right.property_id),
                       ('same_room_type_id', left.room_type_id, right.room_type_id),
                       ('same_area', left.area, right.area),
                       ('same_room_label', left.room_label, right.room_label),
                       ('same_capacity', left.capacity, right.capacity)):
        if a and b:
            features[name] = a == b
    similarity = _similarity(left.name, right.name)
    if similarity is not None:
        features['name_similarity'] = similarity
        # "Melati 2" and "Melati 3" are different buildings however alike they look.
        features['name_numbers_differ'] = ({t for t in left.name if t.isdigit()}
                                           != {t for t in right.name if t.isdigit()})
    a, b = left.precise_location, right.precise_location
    if a and b:
        features['distance_m'] = round(haversine_km(a.lat, a.lon, b.lat, b.lon) * 1000, 1)
        features['location_uncertainty_m'] = (a.uncertainty_m or 0.0) + (b.uncertainty_m or 0.0)
    shared = dict(left.facilities).keys() & dict(right.facilities).keys()
    if shared:
        first, second = dict(left.facilities), dict(right.facilities)
        conflicts = sum(first[f] != second[f] for f in shared)
        features['facility_agreements'] = len(shared) - conflicts
        features['facility_conflicts'] = conflicts
    if left.rent_idr is not None and right.rent_idr is not None:
        low, high = sorted((left.rent_idr, right.rent_idr))
        features['rent_ratio'] = low / high if high else 1.0
        features['rent_differs'] = low != high
    return features
