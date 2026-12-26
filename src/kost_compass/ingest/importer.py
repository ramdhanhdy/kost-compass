"""JSONL and CSV import of offers, and manual entry of normalized facts.

``plan_import`` and ``manual_entry`` are dry runs: they read, validate and report, and
write nothing. ``commit_import`` is the only write. A JSONL line is either a full
``OfferBundle`` (it has ``contract_version``) or a flat record with the ``COLUMNS``
keys; a CSV row is always flat. An empty cell or null is unknown, never zero.
No URL in the input is ever opened.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ..contracts import (
    AcquisitionMode, Availability, AvailabilityState, Cadence, Charge, ChargeCategory, Claim,
    ClaimField, ClaimMethod, ContractError, CoordinatePrecision, DataKind, DueAt, EvidenceKind,
    EvidenceRef, EvidenceStatus, Facility, FacilityFact, FieldError, Location, MonthsFact, Observation,
    OfferBundle, OfferVersion, PromoEligibility, Property, Refundability, ResolutionStatus, RoomType,
    Route, RouteQuality, Sighting, SourcePolicy, Store, TravelMode, Treatment, Unit, CONTRACT_VERSION,
    canonical_json, file_digest, parse_json, text_digest,
)
from ..evidence.reconcile import governing, reconcile
from .policy import USER_SOURCE, check_acquisition, check_fields, check_retention, default_policies
from .redact import redact, redacted_text

MAX_BYTES = 2_000_000
MAX_ROWS = 2_000
PARSER_VERSION = 'ingest-1'

COLUMNS: dict[str, str] = {
    'source_id': f'Where the facts came from; blank means {USER_SOURCE}',
    'record_key': 'Required. Your stable name for this listing and room type',
    'offer_id': 'Optional; derived from source_id and record_key',
    'data_kind': 'Required: real or synthetic',
    'observed_at': 'Required: ISO 8601 with offset, such as 2026-12-26T09:00:00+07:00',
    'source_url': 'Optional link for your reference; never opened',
    'property_name': 'Name of the building',
    'area': 'Neighbourhood, not a street address',
    'room_label': 'Room type name',
    'lat': 'Latitude, together with lon',
    'lon': 'Longitude, together with lat',
    'location_precision': 'property, address, area or unknown',
    'rent_monthly_idr': 'Ordinary rent per month, whole rupiah',
    'rent_interval_idr': 'Price for one whole billing interval, such as a year; needs billing_months',
    'billing_months': 'Months paid at once',
    'minimum_commitment_months': 'Shortest contract in months',
    'promo_rent_idr': 'Promotional rent per month',
    'promo_months': 'How many months the promotion lasts',
    'promo_eligibility': 'confirmed, ineligible or unknown',
    'deposit_idr': 'Deposit in rupiah, or free when none is asked',
    'deposit_refundable': 'yes, no or unknown',
    'electricity_idr': 'Monthly rupiah, or included, free, not_applicable',
    'water_idr': 'Monthly rupiah, or included, free, not_applicable',
    'internet_idr': 'Monthly rupiah, or included, free, not_applicable',
    'parking_idr': 'Monthly rupiah, or included, free, not_applicable',
    'service_idr': 'Monthly rupiah, or included, free, not_applicable',
    'other_monthly_idr': 'Other monthly fees, or free when there are none',
    'setup_fee_idr': 'One-time fee at signing, or free',
    'facilities': 'Present facilities separated by ";"',
    'facilities_absent': 'Facilities stated to be missing, separated by ";"',
    'availability': 'Advertised: available, full or unknown',
    'destination_id': 'Your destination ID; needed for trip values',
    'travel_mode': ', '.join(TravelMode),
    'outbound_minutes': 'Minutes to the destination',
    'return_minutes': 'Minutes back',
    'outbound_cost_idr': 'Fare or cost to the destination',
    'return_cost_idr': 'Fare or cost back',
    'text': 'Optional authorized listing text; redacted before it is kept',
}

_MONTHLY = (
    ('electricity_idr', ChargeCategory.ELECTRICITY, ClaimField.ELECTRICITY_AMOUNT, ClaimField.ELECTRICITY_BILLING),
    ('water_idr', ChargeCategory.WATER, ClaimField.WATER_AMOUNT, ClaimField.WATER_BILLING),
    ('internet_idr', ChargeCategory.INTERNET, ClaimField.INTERNET_AMOUNT, ClaimField.INTERNET_AMOUNT),
    ('parking_idr', ChargeCategory.PARKING, ClaimField.PARKING_AMOUNT, ClaimField.PARKING_AMOUNT),
    ('service_idr', ChargeCategory.SERVICE, ClaimField.SERVICE_AMOUNT, ClaimField.SERVICE_AMOUNT),
    ('other_monthly_idr', ChargeCategory.OTHER, ClaimField.OTHER_MONTHLY, ClaimField.OTHER_MONTHLY),
)
_WORDS = {'included': Treatment.INCLUDED, 'free': Treatment.FREE, 'not_applicable': Treatment.NOT_APPLICABLE}
_YES_NO = {'yes': True, 'no': False, 'unknown': None}
_DIGITS = re.compile(r'[0-9]{1,15}')
_DECIMAL = re.compile(r'-?[0-9]{1,3}(?:\.[0-9]+)?')
_RENT_FIELDS = {ChargeCategory.RENT: ClaimField.RENT_ORDINARY, ChargeCategory.PROMO_RENT: ClaimField.RENT_PROMO}


@dataclass(frozen=True, slots=True)
class Duplicate:
    """``kind``: repeated_in_file (identical, skipped), already_stored_same or
    already_stored_changed (the store decides between unchanged and new_version)."""

    row: int
    kind: str
    offer_id: str
    other_row: int | None = None


@dataclass(frozen=True, slots=True)
class ImportPlan:
    """Result of a dry run. ``bundles`` are what a commit would record."""

    rows: int
    bundles: tuple[OfferBundle, ...]
    errors: tuple[FieldError, ...]
    duplicates: tuple[Duplicate, ...]
    redactions: dict[str, int]
    policies: tuple[SourcePolicy, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


class _Row:
    """Typed reads of one flat record, collecting errors instead of raising."""

    def __init__(self, data: Mapping[str, Any], path: str):
        self.data = data
        self.path = path
        self.errors: list[FieldError] = []

    def fail(self, column: str, code: str, message: str) -> None:
        self.errors.append(FieldError(f'{self.path}.{column}', code, message))

    def raw(self, column: str) -> Any:
        value = self.data.get(column)
        if isinstance(value, str):
            value = value.strip()
        return None if value == '' else value

    def text(self, column: str) -> str | None:
        value = self.raw(column)
        if value is None or isinstance(value, str):
            return value
        self.fail(column, 'invalid_type', 'must be a string')
        return None

    def number(self, column: str, low: int = 0) -> int | None:
        value = self.raw(column)
        if value is None:
            return None
        if isinstance(value, str) and _DIGITS.fullmatch(value):
            value = int(value)
        if type(value) is not int:
            self.fail(column, 'invalid_number', 'must be a whole number without separators')
        elif value < low:
            self.fail(column, 'out_of_range', f'must be at least {low}')
        else:
            return value
        return None

    def coordinate(self, column: str) -> float | None:
        value = self.raw(column)
        if value is None:
            return None
        if isinstance(value, str) and _DECIMAL.fullmatch(value):
            return float(value)
        if type(value) in (int, float):
            return float(value)
        self.fail(column, 'invalid_number', 'must be a decimal number')
        return None

    def amount(self, column: str, words: tuple[str, ...]) -> int | str | None:
        value = self.raw(column)
        if isinstance(value, str) and value.lower() in words:
            return value.lower()
        return self.number(column)

    def choice(self, column: str, choices: tuple[str, ...], default: str | None = None) -> str | None:
        value = self.text(column)
        if value is None:
            return default
        if value.lower() not in choices:
            self.fail(column, 'unknown_value', 'must be one of: ' + ', '.join(choices))
            return default
        return value.lower()


def _short(*parts: object) -> str:
    return text_digest(canonical_json(parts))[7:23]


def _clean_url(row: _Row) -> str | None:
    url = row.text('source_url')
    if url is None:
        return None
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ('http', 'https') and parts.hostname and '@' not in parts.netloc
    except ValueError:
        valid = False
    if not valid:
        row.fail('source_url', 'invalid_format', 'must be an http or https link without a login')
        return None
    # Query and fragment often carry tracking or session values.
    clean = urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))
    # A chat or profile link is a contact, not a listing page.
    if redact(clean, keep_names=True).changed:
        row.fail('source_url', 'private_data', 'looks like a contact, address or credential')
        return None
    return clean


def _build(row: _Row, *, document: str, digest: str | None, number: int | None, method: ClaimMethod,
           redactions: dict[str, int]) -> OfferBundle | None:
    """One flat record as a bundle. ``digest`` null means manual entry."""
    for column in row.data:
        if column not in COLUMNS:
            row.fail(str(column), 'unknown_field', 'is not an import column')

    def label(column: str) -> str | None:
        value = row.text(column)
        if value is None:
            return None
        result = redact(value, keep_names=True)
        _count(redactions, result.counts)
        return result.text

    source_id = row.text('source_id') or USER_SOURCE
    record_key = row.text('record_key')
    if record_key is None:
        row.fail('record_key', 'required', 'is required')
    for column in ('source_id', 'record_key', 'offer_id', 'destination_id'):
        value = row.text(column)
        if value is not None and redact(value, keep_names=True).changed:
            row.fail(column, 'private_data', 'looks like a contact, address or credential')
    data_kind = row.choice('data_kind', tuple(DataKind))
    if data_kind is None and row.raw('data_kind') is None:
        row.fail('data_kind', 'required', 'is required: real or synthetic')
    observed_at = row.text('observed_at')
    observed: datetime | None = None
    if observed_at is None:
        row.fail('observed_at', 'required', 'is required')
    else:
        try:
            observed = datetime.fromisoformat(observed_at)
        except ValueError:
            pass
        if observed is None or observed.utcoffset() is None:
            row.fail('observed_at', 'invalid_format', 'must be an ISO 8601 timestamp with an offset')

    url = _clean_url(row)
    offer_id = row.text('offer_id') or f'imp-{_short(source_id, record_key)}'
    content = {k: row.raw(k) for k in COLUMNS if k != 'observed_at' and row.raw(k) is not None}
    try:
        content_digest = text_digest(canonical_json(content))
    except (TypeError, ValueError):
        row.fail('', 'invalid_type', 'values must be text or numbers')
        return None
    observation_id = f'obs-{_short(source_id, record_key, content_digest, observed_at, digest, number)}'
    evidence_digest = digest or content_digest
    claims: list[Claim] = []

    def claim(column: str, field: ClaimField, value: object, unit: Unit) -> tuple[str, ...]:
        claim_id = f'clm-{observation_id[4:]}-{column}'
        if field == ClaimField.FACILITY:
            claim_id += f'-{len(claims)}'
        ref = (EvidenceRef(kind=EvidenceKind.STRUCTURED, sha256=evidence_digest, document=document,
                           row=number, column=column) if number is not None
               else EvidenceRef(kind=EvidenceKind.STRUCTURED, sha256=evidence_digest, document=document,
                                pointer=f'/{column}'))
        raw_value = str(row.raw(column))
        claims.append(Claim(
            claim_id=claim_id, observation_id=observation_id, subject_id=offer_id, field=field,
            raw_value=raw_value, normalized_value=value, unit=unit, status=EvidenceStatus.OBSERVED,
            evidence_ref=ref, method=method))
        return (claim_id,)

    charges: list[Charge] = []
    rent_id = f'chg-{offer_id}-rent'

    def charge(name: str, category: ChargeCategory, amount: int | None, claim_ids: tuple[str, ...],
               *, treatment: Treatment = Treatment.PAYABLE, cadence: Cadence = Cadence.MONTHLY,
               due_at: DueAt = DueAt.DURING_MONTH, **extra: Any) -> None:
        if treatment == Treatment.NOT_APPLICABLE:
            status, claim_ids = EvidenceStatus.NOT_APPLICABLE, ()
        elif amount is None and treatment != Treatment.INCLUDED:
            status = EvidenceStatus.UNKNOWN
        else:
            status = EvidenceStatus.OBSERVED
        charges.append(Charge(
            charge_id=f'chg-{offer_id}-{name}', offer_version=1, category=category, treatment=treatment,
            amount_idr=amount, cadence=cadence, due_at=due_at, status=status, claim_ids=claim_ids, **extra))

    # Months and rent.
    billing = row.number('billing_months', 1)
    minimum = row.number('minimum_commitment_months', 1)
    billing_claims = claim('billing_months', ClaimField.BILLING_INTERVAL, billing, Unit.MONTHS) if billing else ()
    minimum_claims = (claim('minimum_commitment_months', ClaimField.MINIMUM_COMMITMENT, minimum, Unit.MONTHS)
                      if minimum else ())
    monthly = row.number('rent_monthly_idr')
    interval = row.number('rent_interval_idr')
    if row.raw('rent_interval_idr') is not None:
        if row.raw('rent_monthly_idr') is not None:
            row.fail('rent_interval_idr', 'conflicting_columns', 'give a monthly or an interval price, not both')
        if row.raw('billing_months') is None:
            row.fail('billing_months', 'required', 'is required with rent_interval_idr')
    if interval is not None:
        unit = Unit.IDR_PER_MONTH if billing == 1 else Unit.IDR_PER_YEAR if billing == 12 else Unit.IDR
        charge('rent', ChargeCategory.RENT, interval,
               claim('rent_interval_idr', ClaimField.RENT_ORDINARY, interval, unit),
               cadence=Cadence.PER_INTERVAL, due_at=DueAt.SIGNING)
    else:
        ids = (claim('rent_monthly_idr', ClaimField.RENT_ORDINARY, monthly, Unit.IDR_PER_MONTH)
               if monthly is not None else ())
        charge('rent', ChargeCategory.RENT, monthly, ids, due_at=DueAt.SIGNING)

    promo = row.number('promo_rent_idr')
    promo_months = row.number('promo_months', 1)
    eligibility = row.choice('promo_eligibility', tuple(PromoEligibility), 'unknown')
    if promo is None:
        for column in ('promo_months', 'promo_eligibility'):
            if row.raw(column) is not None and row.raw('promo_rent_idr') is None:
                row.fail(column, 'missing_promo', 'needs promo_rent_idr')
    else:
        ids = claim('promo_rent_idr', ClaimField.RENT_PROMO, promo, Unit.IDR_PER_MONTH)
        if promo_months:
            ids += claim('promo_months', ClaimField.PROMO_MONTHS, promo_months, Unit.MONTHS)
        if eligibility != 'unknown':
            ids += claim('promo_eligibility', ClaimField.PROMO_ELIGIBILITY, eligibility, Unit.LABEL)
        charge('promo', ChargeCategory.PROMO_RENT, promo, ids, due_at=DueAt.SIGNING,
               to_month=promo_months, promo_eligibility=PromoEligibility(eligibility))

    # Deposit.
    deposit = row.amount('deposit_idr', ('free',))
    refundable = row.choice('deposit_refundable', tuple(_YES_NO), 'unknown')
    if deposit == 'free':
        charge('deposit', ChargeCategory.DEPOSIT, 0, claim('deposit_idr', ClaimField.DEPOSIT, 0, Unit.IDR),
               treatment=Treatment.FREE, cadence=Cadence.ONE_TIME, due_at=DueAt.SIGNING)
    elif deposit is not None or refundable != 'unknown':
        ids = claim('deposit_idr', ClaimField.DEPOSIT, deposit, Unit.IDR) if deposit is not None else ()
        state = Refundability.UNKNOWN
        if refundable != 'unknown':
            state = Refundability.REFUNDABLE if _YES_NO[refundable] else Refundability.NONREFUNDABLE
            ids += claim('deposit_refundable', ClaimField.DEPOSIT_REFUNDABLE, _YES_NO[refundable], Unit.BOOLEAN)
        charge('deposit', ChargeCategory.DEPOSIT, deposit, ids, cadence=Cadence.ONE_TIME,
               due_at=DueAt.SIGNING, refundable=state)

    # Monthly extras.
    for column, category, amount_field, billing_field in _MONTHLY:
        value = row.amount(column, tuple(_WORDS))
        if value is None:
            continue
        if isinstance(value, str):
            treatment = _WORDS[value]
            ids = ()
            if treatment != Treatment.NOT_APPLICABLE:
                ids = claim(column, billing_field, value, Unit.LABEL)
            extra = {'included_in': rent_id} if treatment == Treatment.INCLUDED else {}
            charge(category.value, category, 0 if treatment == Treatment.FREE else None, ids,
                   treatment=treatment, **extra)
        else:
            charge(category.value, category, value, claim(column, amount_field, value, Unit.IDR_PER_MONTH))

    setup = row.amount('setup_fee_idr', ('free',))
    if setup is not None:
        amount = 0 if setup == 'free' else setup
        charge('setup', ChargeCategory.SETUP_FEE, amount,
               claim('setup_fee_idr', ClaimField.SETUP_FEE, amount, Unit.IDR),
               treatment=Treatment.FREE if setup == 'free' else Treatment.PAYABLE,
               cadence=Cadence.ONE_TIME, due_at=DueAt.SIGNING,
               refundable=Refundability.NOT_APPLICABLE)

    availability = row.choice('availability', tuple(AvailabilityState), 'unknown')
    availability_claims = (claim('availability', ClaimField.AVAILABILITY, availability, Unit.LABEL)
                           if availability != 'unknown' else ())

    # Facilities.
    facts: dict[Facility, FacilityFact] = {}
    for column, present in (('facilities', True), ('facilities_absent', False)):
        value = row.raw(column)
        if value is None:
            continue
        names = value.split(';') if isinstance(value, str) else value
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            row.fail(column, 'invalid_type', 'must be facility names separated by ";"')
            continue
        for name in filter(None, (n.strip().lower() for n in names)):
            if name not in tuple(Facility):
                row.fail(column, 'unknown_value', 'must be one of: ' + ', '.join(Facility))
            elif Facility(name) in facts:
                row.fail(column, 'duplicate_id', f'{name} appears more than once')
            else:
                facts[Facility(name)] = FacilityFact(
                    facility=Facility(name), present=present, status=EvidenceStatus.OBSERVED,
                    claim_ids=claim(column, ClaimField.FACILITY, present, Unit.BOOLEAN))
                claims[-1] = replace(claims[-1], raw_value=name)

    # Route.
    legs = {column: row.number(column) for column in
            ('outbound_minutes', 'return_minutes', 'outbound_cost_idr', 'return_cost_idr')}
    destination = row.text('destination_id')
    mode = row.choice('travel_mode', tuple(TravelMode))
    routes: tuple[Route, ...] = ()
    if any(row.raw(column) is not None for column in legs):
        for column in ('destination_id', 'travel_mode'):
            if row.raw(column) is None:
                row.fail(column, 'required', 'is required with trip values')
        if destination and mode and observed is not None and observed.utcoffset() is not None:
            ids = ()
            if legs['outbound_minutes'] is not None and legs['return_minutes'] is not None:
                ids += claim('outbound_minutes', ClaimField.ROUNDTRIP_MINUTES,
                             legs['outbound_minutes'] + legs['return_minutes'], Unit.MINUTES)
            if legs['outbound_cost_idr'] is not None and legs['return_cost_idr'] is not None:
                ids += claim('outbound_cost_idr', ClaimField.ROUNDTRIP_COST,
                             legs['outbound_cost_idr'] + legs['return_cost_idr'], Unit.IDR_PER_ROUNDTRIP)
            routes = (Route(
                route_id=f'route-{offer_id}', origin_ref=f'offer:{offer_id}', destination_id=destination,
                mode=TravelMode(mode), source='renter estimate', retrieved_at=observed,
                quality=RouteQuality.USER_ESTIMATE, cache_version=PARSER_VERSION, claim_ids=ids, **legs),)

    # Place and room.
    lat, lon = row.coordinate('lat'), row.coordinate('lon')
    precision = row.choice('location_precision', tuple(CoordinatePrecision), 'unknown')
    if (row.raw('lat') is None) != (row.raw('lon') is None):
        row.fail('lat' if row.raw('lat') is None else 'lon', 'partial_coordinates',
                 'give both coordinates or neither')
    name, area, room_label = label('property_name'), label('area'), label('room_label')
    raw_text = row.text('text')

    if row.errors:
        return None
    try:
        location = prop = room = None
        if lat is not None:
            location = Location(location_id=f'loc-{offer_id}', lat=lat, lon=lon,
                                precision=CoordinatePrecision(precision), source='import')
        if name or area or room_label or facts or location:
            # One property per offer: identity across rows is never inferred here.
            prop = Property(property_id=f'prop-{offer_id}', display_name=name or f'Tanpa nama ({record_key})',
                            area=area, location_id=location.location_id if location else None,
                            resolution_status=ResolutionStatus.UNRESOLVED)
        if room_label or facts:
            room = RoomType(room_type_id=f'room-{offer_id}', property_id=prop.property_id,
                            room_label=room_label or 'Kamar', facilities=tuple(facts.values()))
        texts = ()
        if raw_text is not None:
            _count(redactions, redact(raw_text).counts)
            texts = (redacted_text(raw_text, text_id=f'text-{observation_id[4:]}',
                                   observation_id=observation_id),)
        offer = OfferVersion(
            offer_id=offer_id, version=1, room_type_id=room.room_type_id if room else None,
            observation_id=observation_id, source_offer_key=record_key, charges=tuple(charges),
            billing_interval=MonthsFact(
                months=billing, claim_ids=billing_claims,
                status=EvidenceStatus.OBSERVED if billing else EvidenceStatus.UNKNOWN),
            minimum_commitment=MonthsFact(
                months=minimum, claim_ids=minimum_claims,
                status=EvidenceStatus.OBSERVED if minimum else EvidenceStatus.UNKNOWN),
            availability=Availability(
                state=AvailabilityState(availability), claim_ids=availability_claims,
                status=EvidenceStatus.OBSERVED if availability_claims else EvidenceStatus.UNKNOWN))
        observation = Observation(
            observation_id=observation_id, source_id=source_id, source_record_key=record_key,
            canonical_url=url, observed_at=observed, content_digest=content_digest,
            parser_version=PARSER_VERSION, language='id', data_kind=DataKind(data_kind),
            private_artifact_ref=None, policy_version='unchecked')
        return OfferBundle(
            contract_version=CONTRACT_VERSION, data_kind=DataKind(data_kind), offer=offer,
            observations=(observation,), property=prop, room_type=room, location=location,
            routes=routes, claims=tuple(claims), texts=texts)
    except ContractError as error:
        row.errors.extend(error.under(row.path))
        return None


def _count(total: dict[str, int], found: Mapping[str, int]) -> None:
    for kind, count in found.items():
        total[kind] = total.get(kind, 0) + count


def _private_data(bundle: OfferBundle, path: str) -> list[FieldError]:
    """A supplied bundle cannot be rewritten (spans would move), so it is refused instead."""
    found = [f'texts[{i}].text' for i, t in enumerate(bundle.texts) if redact(t.text).changed]
    labels = [(f'claims[{i}].raw_value', c.raw_value) for i, c in enumerate(bundle.claims)]
    labels += [(f'claims[{i}].normalized_value', c.normalized_value) for i, c in enumerate(bundle.claims)]
    labels += [(f'observations[{i}].canonical_url', o.canonical_url) for i, o in enumerate(bundle.observations)]
    if bundle.property:
        labels += [('property.display_name', bundle.property.display_name), ('property.area', bundle.property.area)]
    if bundle.room_type:
        labels.append(('room_type.room_label', bundle.room_type.room_label))
    labels += [(f'offer.charges[{i}].{name}', getattr(c, name))
               for i, c in enumerate(bundle.offer.charges) for name in ('label', 'conditions')]
    found += [where for where, value in labels
              if isinstance(value, str) and redact(value, keep_names=True).changed]
    return [FieldError(f'{path}.{where}', 'private_data', 'must be redacted before import') for where in found]


def _contradicted(bundle: OfferBundle, path: str) -> list[FieldError]:
    """A rent charge may not read as settled while the bundle's own claims disagree about it:
    the comparison reads the charge, so the conflict would never reach review."""
    room = bundle.room_type
    subjects = {bundle.offer_id, room and room.room_type_id, bundle.property and bundle.property.property_id}
    # One subject, so a claim on the room disagrees with a claim on the offer.
    claims = reconcile([replace(c, subject_id=bundle.offer_id) for c in bundle.claims
                        if c.field in _RENT_FIELDS.values() and c.subject_id in subjects
                        and (type(c.normalized_value) is int or c.status == EvidenceStatus.CONFLICTING)])
    label = room.room_label if room else None
    return [FieldError(f'{path}.offer.charges[{i}].status', 'conflicting_evidence',
                       'claims disagree about this rent; mark the charge conflicting with a null amount')
            for i, charge in enumerate(bundle.offer.charges)
            if charge.category in _RENT_FIELDS
            and charge.status in (EvidenceStatus.OBSERVED, EvidenceStatus.INFERRED)
            and any(c.status == EvidenceStatus.CONFLICTING
                    for c in governing(claims, _RENT_FIELDS[charge.category], label))]


class _Planner:
    def __init__(self, *, mode: AcquisitionMode, now: datetime, store: Store | None,
                 policies: Mapping[str, SourcePolicy] | None):
        self.mode, self.now, self.store = mode, now, store
        self.given = policies or {}
        self.defaults = default_policies()
        self.resolved: dict[str, SourcePolicy | None] = {}
        self.used: dict[str, SourcePolicy] = {}
        self.bundles: list[OfferBundle] = []
        self.errors: list[FieldError] = []
        self.duplicates: list[Duplicate] = []
        self.by_key: dict[tuple[str, str], tuple[int, str, str]] = {}
        self.by_offer: dict[str, tuple[int, tuple[str, str]]] = {}
        self.kind: DataKind | None = None
        self.stored_keys: dict[tuple[str, str], tuple[str, str]] = {}
        self.stored_offers: dict[str, tuple[str, str]] = {}
        for bundle in store.list_offers() if store else ():
            current = _current(bundle)
            key = (current.source_id, bundle.offer.source_offer_key)
            self.stored_keys[key] = (bundle.offer_id, current.content_digest)
            self.stored_offers[bundle.offer_id] = key

    def policy(self, source_id: str) -> SourcePolicy | None:
        if source_id not in self.resolved:
            self.resolved[source_id] = (
                self.given.get(source_id)
                or (self.store.get_policy(source_id) if self.store else None)
                or self.defaults.get(source_id))
        return self.resolved[source_id]

    def add(self, bundle: OfferBundle, number: int, path: str) -> None:
        errors: list[FieldError] = []
        observations = []
        for observation in bundle.observations:
            policy = self.policy(observation.source_id)
            fields = [c.field for c in bundle.claims if c.observation_id == observation.observation_id]
            for decision in (check_acquisition(policy, self.mode, now=self.now),
                             check_retention(policy, now=self.now), check_fields(policy, fields)):
                if not decision:
                    errors.append(FieldError(f'{path}.source_id', decision.code, decision.message))
                    break
            else:
                self.used[observation.source_id] = policy
                if observation.policy_version == 'unchecked':
                    observation = replace(observation, policy_version=policy.policy_version)
            observations.append(observation)
        if self.kind not in (None, bundle.data_kind):
            errors.append(FieldError(f'{path}.data_kind', 'mixed_data_kinds',
                                     'synthetic and real records cannot be imported together'))
        if errors:
            self.errors += errors
            return
        bundle = replace(bundle, observations=tuple(observations))
        current = _current(bundle)
        offer_id = bundle.offer_id
        key = (current.source_id, bundle.offer.source_offer_key)

        seen = self.by_key.get(key)
        if seen is not None:
            row, other_id, content = seen
            if other_id == offer_id and content == current.content_digest:
                self.duplicates.append(Duplicate(number, 'repeated_in_file', offer_id, row))
            else:
                self.errors.append(FieldError(f'{path}.record_key', 'duplicate_id',
                                              f'same source record as {row} with different facts'))
            return
        stored = self.stored_keys.get(key)
        if offer_id in self.by_offer:
            self.errors.append(FieldError(f'{path}.offer_id', 'duplicate_id',
                                          f'already used by {self.by_offer[offer_id][0]}'))
            return
        if (stored and stored[0] != offer_id) or self.stored_offers.get(offer_id, key) != key:
            self.errors.append(FieldError(f'{path}.offer_id', 'identity_conflict',
                                          'does not match the stored offer for this source record'))
            return
        if stored:
            kind = 'already_stored_same' if stored[1] == current.content_digest else 'already_stored_changed'
            self.duplicates.append(Duplicate(number, kind, offer_id))
        self.kind = bundle.data_kind
        self.by_key[key] = (number, offer_id, current.content_digest)
        self.by_offer[offer_id] = (number, key)
        self.bundles.append(bundle)

    def plan(self, rows: int, redactions: dict[str, int]) -> ImportPlan:
        return ImportPlan(rows=rows, bundles=tuple(self.bundles), errors=tuple(self.errors),
                          duplicates=tuple(self.duplicates), redactions=redactions,
                          policies=tuple(self.used.values()))


def _current(bundle: OfferBundle) -> Observation:
    return next(o for o in bundle.observations if o.observation_id == bundle.offer.observation_id)


def _blank(data: Mapping[str, Any]) -> bool:
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in data.values())


def _csv_records(text: str, errors: list[FieldError]) -> list[tuple[int, str, dict[str, Any]]]:
    records: list[tuple[int, str, dict[str, Any]]] = []
    try:
        reader = csv.reader(io.StringIO(text, newline=''), strict=True)
        header = [name.strip() for name in next(reader, [])]
        for name in header:
            if name not in COLUMNS or header.count(name) > 1:
                errors.append(FieldError(f'header.{name}', 'unknown_field', 'is not a column or repeats'))
        if errors:
            return []
        for number, cells in enumerate(reader, 1):
            if not any(cell.strip() for cell in cells):
                continue
            path = f'row[{number}]'
            if len(cells) != len(header):
                errors.append(FieldError(path, 'wrong_length', f'has {len(cells)} cells, expected {len(header)}'))
                continue
            records.append((number, path, dict(zip(header, cells))))
            if len(records) > MAX_ROWS:
                break
    except csv.Error:
        errors.append(FieldError('file', 'invalid_csv', 'is not well formed CSV'))
    return records


def _jsonl_records(text: str, errors: list[FieldError]) -> list[tuple[int, str, dict[str, Any]]]:
    records: list[tuple[int, str, dict[str, Any]]] = []
    for number, line in enumerate(text.split('\n'), 1):
        if not line.strip():
            continue
        path = f'line[{number}]'
        try:
            data = parse_json(line)
        except ContractError as error:
            errors.extend(error.under(path))
            continue
        if not isinstance(data, dict):
            errors.append(FieldError(path, 'invalid_type', 'must be an object'))
        elif not _blank(data):
            records.append((number, path, data))
            if len(records) > MAX_ROWS:
                break
    return records


def plan_import(data: bytes, format: str, *, document: str, now: datetime, store: Store | None = None,
                policies: Mapping[str, SourcePolicy] | None = None) -> ImportPlan:
    """Dry run of a ``jsonl`` or ``csv`` file. ``document`` names it in evidence links.

    ``policies`` overrides the stored and shipped policy of a source ID.
    """
    if format not in ('jsonl', 'csv'):
        raise ValueError('format must be "jsonl" or "csv"')
    planner = _Planner(mode=AcquisitionMode.LOCAL_IMPORT, now=now, store=store, policies=policies)
    redactions: dict[str, int] = {}
    # Only the file name: a directory path can carry a user name.
    document = redact(re.split(r'[\\/]', document)[-1], keep_names=True).text or 'import'

    def refused(code: str, message: str) -> ImportPlan:
        planner.errors.append(FieldError('file', code, message))
        return planner.plan(0, redactions)

    if len(data) > MAX_BYTES:
        return refused('too_large', f'is larger than {MAX_BYTES} bytes')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return refused('invalid_encoding', 'must be UTF-8 text')
    read = _csv_records if format == 'csv' else _jsonl_records
    records = read(text, planner.errors)
    if len(records) > MAX_ROWS:
        planner.errors.clear()
        return refused('too_many_rows', f'has more than {MAX_ROWS} records')

    digest = file_digest(data)
    for number, path, record in records:
        if format == 'jsonl' and 'contract_version' in record:
            try:
                bundle = OfferBundle.from_dict(record)
            except ContractError as error:
                planner.errors.extend(error.under(path))
                continue
            refused_bundle = _private_data(bundle, path) + _contradicted(bundle, path)
            if refused_bundle:
                planner.errors += refused_bundle
                continue
        else:
            row = _Row(record, path)
            bundle = _build(row, document=document, digest=digest, number=number,
                            method=ClaimMethod.STRUCTURED_IMPORT, redactions=redactions)
            planner.errors += row.errors
            if bundle is None:
                continue
        planner.add(bundle, number, path)
    return planner.plan(len(records), redactions)


def manual_entry(facts: Mapping[str, Any], *, now: datetime, store: Store | None = None,
                 policies: Mapping[str, SourcePolicy] | None = None) -> ImportPlan:
    """Dry run of one record typed by the renter, with ``COLUMNS`` keys.

    ``observed_at`` defaults to ``now``.
    """
    planner = _Planner(mode=AcquisitionMode.MANUAL_ENTRY, now=now, store=store, policies=policies)
    redactions: dict[str, int] = {}
    data = dict(facts)
    if not data.get('observed_at'):
        data['observed_at'] = now.isoformat()
    row = _Row(data, 'entry')
    bundle = _build(row, document='manual-entry', digest=None, number=None,
                    method=ClaimMethod.MANUAL_ENTRY, redactions=redactions)
    planner.errors += row.errors
    if bundle is not None:
        planner.add(bundle, 1, 'entry')
    return planner.plan(1, redactions)


def commit_import(plan: ImportPlan, store: Store) -> tuple[Sighting, ...]:
    """Record every bundle of a clean plan. A plan with any error writes nothing."""
    if not plan.ok:
        raise ContractError(plan.errors)
    for policy in plan.policies:
        if store.get_policy(policy.source_id) != policy:
            store.put_policy(policy)
    return tuple(store.record_sighting(bundle) for bundle in plan.bundles)
