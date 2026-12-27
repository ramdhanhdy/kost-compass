"""Build one validated OfferBundle from a flat import row."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ...contracts import (
    CONTRACT_VERSION, Availability, AvailabilityState, Cadence, Charge, ChargeCategory, Claim,
    ClaimField, ClaimMethod, ContractError, CoordinatePrecision, DataKind, DueAt, EvidenceKind,
    EvidenceRef, EvidenceStatus, Facility, FacilityFact, Location, MonthsFact, Observation,
    OfferBundle, OfferVersion, PromoEligibility, Property, Refundability, ResolutionStatus,
    RoomType, Route, RouteQuality, TravelMode, Treatment, Unit, canonical_json, text_digest,
)
from ..policy import USER_SOURCE
from ..redact import redact, redacted_text
from .model import COLUMNS, PARSER_VERSION, _MONTHLY, _Row, _WORDS, _YES_NO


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

