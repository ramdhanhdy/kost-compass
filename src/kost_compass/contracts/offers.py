"""Source, evidence, property and offer records."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
import math
from typing import Annotated, Any

from .base import (
    CONTRACT_VERSION, ContractError, Count, Digest, FieldError, Idr, Positive, Probability, Record,
    Scalar, _NonEmpty, _Pattern, _Range, text_digest,
)
from .enums import (
    AcquisitionMode, AvailabilityState, Cadence, ChargeCategory, ClaimField, ClaimMethod,
    CoordinatePrecision, DataKind, DueAt, EvidenceKind, EvidenceStatus, Facility, Legs, Permission,
    PromoEligibility, PublicationScope, Refundability, ResolutionStatus, RouteQuality, TravelMode,
    Treatment, Unit, ValueBound,
)

__all__ = [
    'Availability', 'Charge', 'Claim', 'EvidenceRef', 'FacilityFact', 'Location', 'MonthsFact',
    'Observation', 'OfferBundle', 'OfferVersion', 'Property', 'RedactedText', 'RoomType', 'Route',
    'SourcePolicy', 'TravelPass', 'verify_span',
]

# --- Sources and evidence -------------------------------------------------

_KNOWN = (EvidenceStatus.OBSERVED, EvidenceStatus.INFERRED, EvidenceStatus.USER_ASSUMED)
_UNRESOLVED = (EvidenceStatus.UNKNOWN, EvidenceStatus.CONFLICTING)


def _provenance(has_value: bool, status: EvidenceStatus, claim_ids: tuple[str, ...],
                assumption_id: str | None) -> Iterator[FieldError]:
    """Value, status and origin must tell the same story."""
    if has_value and status not in _KNOWN:
        yield FieldError('status', 'status_mismatch', f'a known value cannot have status {status}')
    if not has_value and status in _KNOWN:
        yield FieldError('status', 'status_mismatch', f'a missing value cannot have status {status}')
    if status in (EvidenceStatus.OBSERVED, EvidenceStatus.INFERRED) and not claim_ids:
        yield FieldError('claim_ids', 'missing_evidence', f'{status} needs at least one claim')
    if (status == EvidenceStatus.USER_ASSUMED) != (assumption_id is not None):
        yield FieldError('assumption_id', 'status_mismatch', 'is required with user_assumed and only then')


@dataclass(frozen=True, slots=True, kw_only=True)
class SourcePolicy(Record):
    source_id: str
    policy_version: str
    reviewed_at: datetime | None
    evidence_url: str | None
    permission_ref: str | None
    scope: str
    acquisition_modes: tuple[AcquisitionMode, ...]
    allowed_fields: tuple[ClaimField, ...]
    external_processing: Permission
    retention: Permission
    retention_days: Positive | None
    publication_scope: PublicationScope
    attribution: str | None
    review_by: date | None
    reviewer: str | None
    notes: str | None = None

    def _check(self) -> Iterator[FieldError]:
        granted = (self.acquisition_modes or self.external_processing == Permission.ALLOWED
                   or self.retention == Permission.ALLOWED or self.publication_scope != PublicationScope.NONE)
        if granted:
            if self.evidence_url is None and self.permission_ref is None:
                yield FieldError('permission_ref', 'missing_basis',
                                 'a granted action needs evidence_url or permission_ref')
            for name in ('reviewed_at', 'reviewer'):
                if getattr(self, name) is None:
                    yield FieldError(name, 'missing_basis', 'is required when any action is granted')


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation(Record):
    """One immutable sighting of one source record."""

    observation_id: str
    source_id: str
    source_record_key: str
    canonical_url: str | None
    observed_at: datetime
    content_digest: Digest
    parser_version: str
    language: str
    data_kind: DataKind
    private_artifact_ref: str | None
    policy_version: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RedactedText(Record):
    """Text that may be shown and quoted. Span offsets count characters of ``text``."""

    text_id: str
    observation_id: str
    language: str
    text: str
    sha256: Digest

    def _check(self) -> Iterator[FieldError]:
        if text_digest(self.text) != self.sha256:
            yield FieldError('sha256', 'digest_mismatch', 'does not match text')


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceRef(Record):
    """``text_span``: text_id, sha256, start, end. ``structured``: document, sha256 and
    either a JSON pointer or a row (first data row is 1) and column name."""

    kind: EvidenceKind
    sha256: Digest
    text_id: str | None = None
    start: Count | None = None
    end: Positive | None = None
    quote: str | None = None
    document: str | None = None
    pointer: str | None = None
    row: Positive | None = None
    column: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.kind == EvidenceKind.TEXT_SPAN:
            needed, banned = ('text_id', 'start', 'end'), ('document', 'pointer', 'row', 'column')
        else:
            needed, banned = ('document',), ('text_id', 'start', 'end', 'quote')
            cell = self.row is not None and self.column is not None
            if (self.pointer is None) == (not cell) or (self.pointer is not None and (self.row or self.column)):
                yield FieldError('pointer', 'invalid_evidence', 'give a pointer or a row and column, not both')
            if self.pointer is not None and not self.pointer.startswith('/'):
                yield FieldError('pointer', 'invalid_format', 'must be a JSON pointer starting with /')
        for name in needed:
            if getattr(self, name) is None:
                yield FieldError(name, 'required', f'is required for {self.kind}')
        for name in banned:
            if getattr(self, name) is not None:
                yield FieldError(name, 'invalid_evidence', f'is not used for {self.kind}')
        if self.start is not None and self.end is not None:
            if self.end <= self.start:
                yield FieldError('end', 'invalid_span', 'must be greater than start')
            elif self.quote is not None and len(self.quote) != self.end - self.start:
                yield FieldError('quote', 'span_mismatch', 'length differs from the span')


def verify_span(ref: EvidenceRef, text: str) -> str:
    """Return the cited characters, or raise when hash, bounds or quote do not match."""
    if ref.kind != EvidenceKind.TEXT_SPAN:
        raise ContractError([FieldError('kind', 'invalid_evidence', 'is not a text span')])
    if text_digest(text) != ref.sha256:
        raise ContractError([FieldError('sha256', 'digest_mismatch', 'does not match the retained text')])
    assert ref.start is not None and ref.end is not None
    if ref.end > len(text):
        raise ContractError([FieldError('end', 'invalid_span', 'is past the end of the text')])
    found = text[ref.start:ref.end]
    if ref.quote is not None and ref.quote != found:
        raise ContractError([FieldError('quote', 'span_mismatch', 'does not match the text at the span')])
    return found


_MONEY_UNITS = (Unit.IDR, Unit.IDR_PER_MONTH, Unit.IDR_PER_YEAR, Unit.IDR_PER_DAY, Unit.IDR_PER_ROUNDTRIP)


@dataclass(frozen=True, slots=True, kw_only=True)
class Claim(Record):
    """What one observation says about one field. ``subject_id`` is an offer, room type
    or property ID; ``scope_label`` keeps an unresolved room name such as "deluxe"."""

    claim_id: str
    observation_id: str
    subject_id: str
    field: ClaimField
    raw_value: str | None
    normalized_value: Scalar | None
    unit: Unit
    status: EvidenceStatus
    evidence_ref: EvidenceRef
    method: ClaimMethod
    bound: ValueBound = ValueBound.EXACT
    scope_label: str | None = None
    confidence: Probability | None = None
    model_run_id: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None

    def _check(self) -> Iterator[FieldError]:
        value = self.normalized_value
        if self.status == EvidenceStatus.USER_ASSUMED:
            yield FieldError('status', 'status_mismatch', 'an assumption belongs in the scenario, not in a claim')
        if self.status in _KNOWN and value is None:
            yield FieldError('normalized_value', 'status_mismatch', f'is required with status {self.status}')
        if self.status in (EvidenceStatus.UNKNOWN, EvidenceStatus.NOT_APPLICABLE) and value is not None:
            yield FieldError('normalized_value', 'status_mismatch', f'must be null with status {self.status}')
        if value is not None and self.unit in _MONEY_UNITS and (type(value) is not int or value < 0):
            yield FieldError('normalized_value', 'invalid_money', 'must be a nonnegative integer amount in IDR')
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            yield FieldError('valid_to', 'invalid_range', 'must not be before valid_from')


# --- Places, rooms and offers ---------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class Location(Record):
    location_id: str
    lat: Annotated[float, _Range(-90, 90)] | None
    lon: Annotated[float, _Range(-180, 180)] | None
    precision: CoordinatePrecision
    source: str
    measured_at: datetime | None = None
    uncertainty_m: Annotated[float, _Range(0)] | None = None
    raw_lat: str | None = None
    raw_lon: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if (self.lat is None) != (self.lon is None):
            yield FieldError('lat' if self.lat is None else 'lon', 'partial_coordinates',
                             'give both coordinates or neither')
        elif self.lat is None and self.precision != CoordinatePrecision.UNKNOWN:
            yield FieldError('precision', 'status_mismatch', 'must be unknown without coordinates')


@dataclass(frozen=True, slots=True, kw_only=True)
class Property(Record):
    property_id: str
    display_name: str
    area: str | None
    location_id: str | None
    resolution_status: ResolutionStatus


@dataclass(frozen=True, slots=True, kw_only=True)
class FacilityFact(Record):
    facility: Facility
    present: bool | None
    status: EvidenceStatus
    claim_ids: tuple[str, ...] = ()
    assumption_id: str | None = None

    def _check(self) -> Iterator[FieldError]:
        return _provenance(self.present is not None, self.status, self.claim_ids, self.assumption_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomType(Record):
    room_type_id: str
    property_id: str
    room_label: str
    facilities: tuple[FacilityFact, ...]
    capacity: Positive | None = None

    def _check(self) -> Iterator[FieldError]:
        return _duplicates('facilities', 'facility', [f.facility for f in self.facilities])


@dataclass(frozen=True, slots=True, kw_only=True)
class MonthsFact(Record):
    months: Positive | None
    status: EvidenceStatus
    claim_ids: tuple[str, ...] = ()
    assumption_id: str | None = None

    def _check(self) -> Iterator[FieldError]:
        return _provenance(self.months is not None, self.status, self.claim_ids, self.assumption_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class Availability(Record):
    """Advertised only. It never says a room is vacant today."""

    state: AvailabilityState
    status: EvidenceStatus
    claim_ids: tuple[str, ...] = ()
    assumption_id: str | None = None

    def _check(self) -> Iterator[FieldError]:
        return _provenance(self.state != AvailabilityState.UNKNOWN, self.status, self.claim_ids,
                           self.assumption_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class Charge(Record):
    """One price component. docs/CONTRACTS.md defines how each treatment counts."""

    charge_id: str
    offer_version: Positive
    category: ChargeCategory
    treatment: Treatment
    amount_idr: Idr | None
    cadence: Cadence
    due_at: DueAt
    status: EvidenceStatus
    from_month: Positive = 1
    to_month: Positive | None = None
    label: str | None = None
    amount_min_idr: Idr | None = None
    amount_max_idr: Idr | None = None
    included_in: str | None = None
    refundable: Refundability = Refundability.NOT_APPLICABLE
    promo_eligibility: PromoEligibility | None = None
    conditions: str | None = None
    claim_ids: tuple[str, ...] = ()
    assumption_id: str | None = None

    def _check(self) -> Iterator[FieldError]:
        treatment, category = self.treatment, self.category
        if self.charge_id in tuple(ChargeCategory):
            yield FieldError('charge_id', 'reserved_id', 'must not be a category name')
        if self.to_month is not None and self.to_month < self.from_month:
            yield FieldError('to_month', 'invalid_range', 'must not be before from_month')

        bounded = self.amount_min_idr is not None or self.amount_max_idr is not None
        open_amount = treatment in (Treatment.PAYABLE, Treatment.CAPPED)
        if bounded and (self.amount_idr is not None or not open_amount):
            yield FieldError('amount_min_idr', 'invalid_range', 'a range is only for an amount that is not exact')
        if (self.amount_min_idr is not None and self.amount_max_idr is not None
                and self.amount_max_idr < self.amount_min_idr):
            yield FieldError('amount_max_idr', 'invalid_range', 'must not be below amount_min_idr')

        if treatment == Treatment.FREE and self.amount_idr != 0:
            yield FieldError('amount_idr', 'status_mismatch', 'must be 0 when the charge is free')
        if treatment in (Treatment.INCLUDED, Treatment.NOT_APPLICABLE) and self.amount_idr is not None:
            yield FieldError('amount_idr', 'status_mismatch', f'must be null when {treatment}')
        if (treatment in (Treatment.INCLUDED, Treatment.CAPPED)) != (self.included_in is not None):
            yield FieldError('included_in', 'status_mismatch', 'is required for included or capped and only then')
        if treatment == Treatment.CAPPED and self.conditions is None:
            yield FieldError('conditions', 'required', 'must state the cap')
        if (treatment == Treatment.NOT_APPLICABLE) != (self.status == EvidenceStatus.NOT_APPLICABLE):
            yield FieldError('status', 'status_mismatch', 'not_applicable must be set on both treatment and status')
        else:
            known = self.amount_idr is not None or bounded or treatment == Treatment.INCLUDED
            # A conflict may keep the range its competing claims span.
            if not (bounded and self.status in _UNRESOLVED):
                yield from _provenance(known, self.status, self.claim_ids, self.assumption_id)

        if category in (ChargeCategory.RENT, ChargeCategory.PROMO_RENT):
            if self.cadence not in (Cadence.MONTHLY, Cadence.PER_INTERVAL):
                yield FieldError('cadence', 'invalid_cadence', 'rent is monthly or per_interval')
        elif self.cadence == Cadence.PER_INTERVAL:
            yield FieldError('cadence', 'invalid_cadence', 'per_interval is only for rent')
        if category == ChargeCategory.DEPOSIT:
            if self.cadence != Cadence.ONE_TIME:
                yield FieldError('cadence', 'invalid_cadence', 'a deposit is one_time')
            if treatment == Treatment.PAYABLE and self.refundable == Refundability.NOT_APPLICABLE:
                yield FieldError('refundable', 'required', 'a deposit is refundable, nonrefundable or unknown')
        if (category == ChargeCategory.PROMO_RENT) != (self.promo_eligibility is not None):
            yield FieldError('promo_eligibility', 'status_mismatch', 'is required for promo_rent and only then')


def _duplicates(path: str, key: str, values: Sequence[str]) -> Iterator[FieldError]:
    seen: set[str] = set()
    for i, value in enumerate(values):
        if value in seen:
            yield FieldError(f'{path}[{i}].{key}', 'duplicate_id', f'{value} appears more than once')
        seen.add(value)


@dataclass(frozen=True, slots=True, kw_only=True)
class OfferVersion(Record):
    """One version of one advertised price for one room type."""

    offer_id: str
    version: Positive
    room_type_id: str | None
    observation_id: str
    source_offer_key: str
    billing_interval: MonthsFact
    charges: tuple[Charge, ...]
    minimum_commitment: MonthsFact
    availability: Availability
    effective_from: date | None = None
    effective_to: date | None = None
    supersedes: Positive | None = None

    def _check(self) -> Iterator[FieldError]:
        yield from _duplicates('charges', 'charge_id', [c.charge_id for c in self.charges])
        by_id = {c.charge_id: c for c in self.charges}
        covered: dict[ChargeCategory, list[Charge]] = {}
        for i, charge in enumerate(self.charges):
            path = f'charges[{i}]'
            if charge.offer_version != self.version:
                yield FieldError(f'{path}.offer_version', 'version_mismatch', 'must equal the offer version')
            if charge.included_in is not None:
                parent = by_id.get(charge.included_in)
                if parent is None or parent.treatment != Treatment.PAYABLE:
                    yield FieldError(f'{path}.included_in', 'unknown_reference',
                                     'must name a payable charge of this offer')
            if charge.category in (ChargeCategory.RENT, ChargeCategory.PROMO_RENT):
                others = covered.setdefault(charge.category, [])
                if any(charge.from_month <= (o.to_month or math.inf)
                       and o.from_month <= (charge.to_month or math.inf) for o in others):
                    yield FieldError(f'{path}.from_month', 'overlapping_months',
                                     f'overlaps another {charge.category} charge')
                others.append(charge)
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            yield FieldError('effective_to', 'invalid_range', 'must not be before effective_from')
        if self.supersedes is not None and self.supersedes >= self.version:
            yield FieldError('supersedes', 'invalid_range', 'must be an earlier version')

    def with_version(self, version: int, supersedes: int | None) -> OfferVersion:
        """The same facts under another version number, charges included."""
        return replace(self, version=version, supersedes=supersedes,
                       charges=tuple(replace(c, offer_version=version) for c in self.charges))


@dataclass(frozen=True, slots=True, kw_only=True)
class TravelPass(Record):
    monthly_idr: Idr | None
    covers: Legs
    payable_at_zero_days: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Route(Record):
    """Both legs of one commute. A missing leg stays null; it is never doubled or guessed.
    ``travel_pass`` null means the described journey uses no pass."""

    route_id: str
    origin_ref: str
    destination_id: str
    mode: TravelMode
    outbound_minutes: Count | None
    return_minutes: Count | None
    outbound_cost_idr: Idr | None
    return_cost_idr: Idr | None
    source: str
    retrieved_at: datetime
    quality: RouteQuality
    cache_version: str
    departure_window: Annotated[str, _Pattern(
        r'([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d', 'must look like 07:00-08:00')] | None = None
    service_date: date | None = None
    travel_pass: TravelPass | None = None
    claim_ids: tuple[str, ...] = ()

    @property
    def roundtrip_minutes(self) -> int | None:
        if self.outbound_minutes is None or self.return_minutes is None:
            return None
        return self.outbound_minutes + self.return_minutes


@dataclass(frozen=True, slots=True, kw_only=True)
class OfferBundle(Record):
    """One line of offers.jsonl: an offer with everything needed to assess and explain it."""

    # Above the fields: the field named ``property`` hides the builtin below it.
    @property
    def offer_id(self) -> str:
        return self.offer.offer_id

    contract_version: str
    data_kind: DataKind
    offer: OfferVersion
    observations: Annotated[tuple[Observation, ...], _NonEmpty()]
    property: Property | None = None
    room_type: RoomType | None = None
    location: Location | None = None
    routes: tuple[Route, ...] = ()
    claims: tuple[Claim, ...] = ()
    texts: tuple[RedactedText, ...] = ()

    def _check(self) -> Iterator[FieldError]:
        if self.contract_version != CONTRACT_VERSION:
            yield FieldError('contract_version', 'unsupported_version', f'must be {CONTRACT_VERSION}')
        observations = {o.observation_id for o in self.observations}
        texts = {t.text_id: t for t in self.texts}
        claims = {c.claim_id for c in self.claims}
        yield from _duplicates('observations', 'observation_id', [o.observation_id for o in self.observations])
        yield from _duplicates('texts', 'text_id', [t.text_id for t in self.texts])
        yield from _duplicates('claims', 'claim_id', [c.claim_id for c in self.claims])
        yield from _duplicates('routes', 'route_id', [r.route_id for r in self.routes])
        for i, observation in enumerate(self.observations):
            if observation.data_kind != self.data_kind:
                yield FieldError(f'observations[{i}].data_kind', 'mixed_data_kinds', 'must equal the bundle data_kind')
        if self.offer.observation_id not in observations:
            yield FieldError('offer.observation_id', 'unknown_reference', 'is not in observations')

        room_id = self.room_type.room_type_id if self.room_type else None
        if self.offer.room_type_id != room_id:
            yield FieldError('offer.room_type_id', 'unknown_reference', 'must match room_type')
        if self.room_type and (self.property is None or self.room_type.property_id != self.property.property_id):
            yield FieldError('room_type.property_id', 'unknown_reference', 'must match property')
        location_id = self.location.location_id if self.location else None
        if (self.property.location_id if self.property else None) != location_id:
            yield FieldError('location', 'unknown_reference', 'must match property.location_id')

        for i, text in enumerate(self.texts):
            if text.observation_id not in observations:
                yield FieldError(f'texts[{i}].observation_id', 'unknown_reference', 'is not in observations')
        for i, claim in enumerate(self.claims):
            path = f'claims[{i}]'
            if claim.observation_id not in observations:
                yield FieldError(f'{path}.observation_id', 'unknown_reference', 'is not in observations')
            ref = claim.evidence_ref
            # A text may be withheld from the bundle; a text that is here must match.
            if ref.text_id in texts:
                text = texts[ref.text_id]
                if text.observation_id != claim.observation_id:
                    yield FieldError(f'{path}.evidence_ref.text_id', 'unknown_reference',
                                     'belongs to another observation')
                try:
                    verify_span(ref, text.text)
                except ContractError as error:
                    yield from error.under(f'{path}.evidence_ref')

        for path, item in self._sourced():
            for claim_id in item.claim_ids:
                if claim_id not in claims:
                    yield FieldError(f'{path}.claim_ids', 'unknown_reference', f'{claim_id} is not in claims')
            if getattr(item, 'assumption_id', None) is not None:
                yield FieldError(f'{path}.assumption_id', 'assumption_in_offer',
                                 'an assumption belongs in the scenario')

    def _sourced(self) -> Iterator[tuple[str, Any]]:
        yield 'offer.billing_interval', self.offer.billing_interval
        yield 'offer.minimum_commitment', self.offer.minimum_commitment
        yield 'offer.availability', self.offer.availability
        for i, charge in enumerate(self.offer.charges):
            yield f'offer.charges[{i}]', charge
        for i, route in enumerate(self.routes):
            yield f'routes[{i}]', route
        for i, fact in enumerate(self.room_type.facilities if self.room_type else ()):
            yield f'room_type.facilities[{i}]', fact

