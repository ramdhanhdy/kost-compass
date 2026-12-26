"""Shared records, validation and JSON boundary. Frozen; see docs/CONTRACTS.md.

Every record validates itself when it is constructed, whether from Python values
or from decoded JSON, and reports every bad field at once with its path.
Money is a nonnegative ``int`` of rupiah. ``None`` always means unknown, never zero.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import MISSING, dataclass, fields, replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
from types import NoneType, UnionType
from typing import Annotated, Any, Protocol, Self, Union, get_args, get_origin, get_type_hints

CONTRACT_VERSION = '1.0'


# --- Errors ---------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class FieldError:
    """One problem. ``code`` is stable; ``message`` is English developer text."""

    path: str
    code: str
    message: str


class ContractError(ValueError):
    """Invalid boundary data. ``errors`` holds one entry per bad field."""

    def __init__(self, errors: Sequence[FieldError]):
        self.errors = tuple(errors)
        super().__init__('; '.join(f'{e.path or "$"}: {e.message}' for e in self.errors))

    def under(self, prefix: str) -> list[FieldError]:
        return [FieldError(_join(prefix, e.path), e.code, e.message) for e in self.errors]


class StaleVersionError(RuntimeError):
    """A write named a version that is no longer current (HTTP 409)."""


class ReplayMissError(LookupError):
    """An offline replay has no stored result for the key. Never fall back to the network."""


# --- Validation engine ----------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Range:
    low: int | None = None
    high: int | None = None


@dataclass(frozen=True, slots=True)
class _Pattern:
    regex: str
    hint: str


@dataclass(frozen=True, slots=True)
class _NonEmpty:
    pass


@dataclass(frozen=True, slots=True)
class _Scalar:
    pass


Idr = Annotated[int, _Range(0)]
Count = Annotated[int, _Range(0)]
Positive = Annotated[int, _Range(1)]
OfficeDays = Annotated[int, _Range(0, 31)]
Probability = Annotated[float, _Range(0, 1)]
Cost = Annotated[Decimal, _Range(0)]
Digest = Annotated[str, _Pattern(r'sha256:[0-9a-f]{64}', 'must be "sha256:" and 64 lowercase hex digits')]
Scalar = Annotated[object, _Scalar()]  # str, bool, int or finite float

_ISO_DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
_SURROGATE = re.compile('[\ud800-\udfff]')


def _join(prefix: str, path: str) -> str:
    if not prefix or not path:
        return prefix or path
    return prefix + path if path.startswith('[') else f'{prefix}.{path}'


@lru_cache(maxsize=None)
def _hints(cls: type) -> dict[str, Any]:
    return get_type_hints(cls, include_extras=True)


def _constraint_error(rule: object, value: Any) -> tuple[str, str] | None:
    if isinstance(rule, _Range):
        if rule.low is not None and value < rule.low:
            return 'out_of_range', f'must be at least {rule.low}'
        if rule.high is not None and value > rule.high:
            return 'out_of_range', f'must be at most {rule.high}'
    elif isinstance(rule, _Pattern):
        if not re.fullmatch(rule.regex, value):
            return 'invalid_format', rule.hint
    elif isinstance(rule, _NonEmpty):
        if not value:
            return 'empty', 'must contain at least one item'
    elif isinstance(rule, _Scalar):
        if type(value) is float and not math.isfinite(value):
            return 'not_finite', 'must be finite'
        if type(value) not in (str, bool, int, float):
            return 'invalid_type', 'must be a string, boolean or number'
    return None


def _convert(hint: Any, value: Any, path: str, errors: list[FieldError]) -> Any:
    """Check ``value`` against ``hint``; accepts the Python form or its JSON form."""

    def fail(code: str, message: str) -> None:
        errors.append(FieldError(path, code, message))

    origin = get_origin(hint)
    if origin is Annotated:
        base, *rules = get_args(hint)
        before = len(errors)
        value = _convert(base, value, path, errors)
        if len(errors) == before:
            for rule in rules:
                problem = _constraint_error(rule, value)
                if problem:
                    fail(*problem)
                    break
        return value
    if origin in (Union, UnionType):
        if value is None:
            return None
        inner = next(arg for arg in get_args(hint) if arg is not NoneType)
        return _convert(inner, value, path, errors)
    if hint is object:
        return value
    if value is None:
        return fail('required', 'must not be null')
    if origin is tuple:
        if not isinstance(value, (list, tuple)):
            return fail('invalid_type', 'must be an array')
        item = get_args(hint)[0]
        return tuple(_convert(item, entry, f'{path}[{i}]', errors) for i, entry in enumerate(value))
    if origin is dict:
        if not isinstance(value, Mapping):
            return fail('invalid_type', 'must be an object')
        item = get_args(hint)[1]
        result = {}
        for key, entry in value.items():
            if not isinstance(key, str):
                fail('invalid_type', 'keys must be strings')
                continue
            result[key] = _convert(item, entry, f'{path}.{key}', errors)
        return result
    if issubclass(hint, Record):
        if isinstance(value, hint):
            return value
        if not isinstance(value, Mapping):
            return fail('invalid_type', 'must be an object')
        try:
            return hint.from_dict(value)
        except ContractError as error:
            errors.extend(error.under(path))
            return None
    if issubclass(hint, StrEnum):
        try:
            return hint(value)
        except ValueError:
            return fail('unknown_value', 'must be one of: ' + ', '.join(hint))
    if hint is bool:
        return value if type(value) is bool else fail('invalid_type', 'must be true or false')
    if hint is int:
        return value if type(value) is int else fail('invalid_type', 'must be an integer')
    if hint is float:
        if type(value) not in (int, float):
            return fail('invalid_type', 'must be a number')
        return float(value) if math.isfinite(value) else fail('not_finite', 'must be finite')
    if hint is str:
        if not isinstance(value, str):
            return fail('invalid_type', 'must be a string')
        if _SURROGATE.search(value):
            return fail('invalid_text', 'contains a character that UTF-8 cannot store')
        return value if value.strip() else fail('blank', 'must not be blank')
    if hint is Decimal:
        if not isinstance(value, (str, Decimal)):
            return fail('invalid_type', 'must be a decimal string')
        try:
            number = Decimal(value)
        except InvalidOperation:
            return fail('invalid_format', 'must be a decimal string')
        return number if number.is_finite() else fail('not_finite', 'must be finite')
    if hint is datetime:
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return fail('invalid_format', 'must be an ISO 8601 timestamp with an offset')
        if not isinstance(value, datetime):
            return fail('invalid_type', 'must be an ISO 8601 timestamp with an offset')
        if value.utcoffset() is None:
            return fail('missing_offset', 'must include a UTC offset')
        try:
            return value.astimezone(timezone.utc)
        except OverflowError:
            return fail('out_of_range', 'is outside the supported years')
    if hint is date:
        if type(value) is date:
            return value
        if isinstance(value, str) and _ISO_DATE.fullmatch(value):
            try:
                return date.fromisoformat(value)
            except ValueError:
                pass
        return fail('invalid_format', 'must be a date as YYYY-MM-DD')
    raise TypeError(f'Unsupported contract type at {path}: {hint!r}')


def _plain(value: Any) -> Any:
    if isinstance(value, Record):
        return value.to_dict()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


class Record:
    """Base of every contract record. Change one with ``dataclasses.replace``."""

    __slots__ = ()

    def __post_init__(self) -> None:
        errors: list[FieldError] = []
        for name, hint in _hints(type(self)).items():
            object.__setattr__(self, name, _convert(hint, getattr(self, name), name, errors))
        if not errors:
            errors.extend(self._check())
        if errors:
            raise ContractError(errors)

    def _check(self) -> Iterator[FieldError]:
        """Yield cross-field problems. Runs only when each field is valid alone."""
        return iter(())

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        if not isinstance(data, Mapping):
            raise ContractError([FieldError('', 'invalid_type', 'must be an object')])
        known = {f.name: f for f in fields(cls)}  # type: ignore[arg-type]
        errors = [FieldError(str(key), 'unknown_field', 'is not a field of this record')
                  for key in data if key not in known]
        errors += [FieldError(name, 'required', 'is required') for name, f in known.items()
                   if name not in data and f.default is MISSING and f.default_factory is MISSING]
        if errors:
            hints = _hints(cls)
            for name in known:
                if name in data:
                    _convert(hints[name], data[name], name, errors)
            raise ContractError(errors)
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: _plain(getattr(self, f.name)) for f in fields(self)}  # type: ignore[arg-type]

    @classmethod
    def from_json(cls, text: str) -> Self:
        return cls.from_dict(parse_json(text))

    def to_json(self) -> str:
        """Canonical JSON: sorted keys, compact, UTF-8 text."""
        return canonical_json(self.to_dict())


# --- JSON, digests, money text --------------------------------------------

def _reject_constant(token: str) -> None:
    raise ContractError([FieldError('', 'not_finite', f'{token} is not allowed')])


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError([FieldError(key, 'duplicate_key', 'appears twice in one object')])
        result[key] = value
    return result


def parse_json(text: str) -> Any:
    """Strict JSON: no NaN or Infinity, no repeated keys."""
    try:
        return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_keys)
    except json.JSONDecodeError as error:
        raise ContractError([FieldError('', 'invalid_json',
                                        f'invalid JSON at line {error.lineno} column {error.colno}')]) from None
    except ContractError:
        raise
    except (ValueError, RecursionError):  # an integer with thousands of digits, or endless nesting
        raise ContractError([FieldError('', 'invalid_json', 'number or nesting is too large')]) from None


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def text_digest(text: str) -> str:
    """Digest of the exact text, as UTF-8. Offsets in a text span refer to this text."""
    return 'sha256:' + hashlib.sha256(text.encode('utf-8')).hexdigest()


def file_digest(data: bytes) -> str:
    """Digest of a UTF-8 text file with CRLF read as LF, so Git checkouts agree across systems."""
    return 'sha256:' + hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def format_idr(amount: int) -> str:
    """Rp360.000"""
    return 'Rp' + f'{amount:,}'.replace(',', '.')


# --- Enumerations ---------------------------------------------------------

class DataKind(StrEnum):
    SYNTHETIC = 'synthetic'
    REAL = 'real'


class EvidenceStatus(StrEnum):
    OBSERVED = 'observed'
    INFERRED = 'inferred'
    USER_ASSUMED = 'user_assumed'
    UNKNOWN = 'unknown'
    CONFLICTING = 'conflicting'
    NOT_APPLICABLE = 'not_applicable'


class ChargeCategory(StrEnum):
    RENT = 'rent'
    PROMO_RENT = 'promo_rent'
    DEPOSIT = 'deposit'
    ELECTRICITY = 'electricity'
    WATER = 'water'
    INTERNET = 'internet'
    PARKING = 'parking'
    SERVICE = 'service'
    SETUP_FEE = 'setup_fee'
    OTHER = 'other'


class Treatment(StrEnum):
    PAYABLE = 'payable'
    INCLUDED = 'included'
    CAPPED = 'capped'
    FREE = 'free'
    NOT_APPLICABLE = 'not_applicable'


class Cadence(StrEnum):
    MONTHLY = 'monthly'
    PER_INTERVAL = 'per_interval'
    PER_OFFICE_DAY = 'per_office_day'
    ONE_TIME = 'one_time'


class DueAt(StrEnum):
    SIGNING = 'signing'
    DURING_MONTH = 'during_month'
    UNKNOWN = 'unknown'


class Refundability(StrEnum):
    REFUNDABLE = 'refundable'
    NONREFUNDABLE = 'nonrefundable'
    UNKNOWN = 'unknown'
    NOT_APPLICABLE = 'not_applicable'


class PromoEligibility(StrEnum):
    CONFIRMED = 'confirmed'
    INELIGIBLE = 'ineligible'
    UNKNOWN = 'unknown'


class AvailabilityState(StrEnum):
    AVAILABLE = 'available'
    FULL = 'full'
    UNKNOWN = 'unknown'


class Facility(StrEnum):
    PRIVATE_BATHROOM = 'private_bathroom'
    AIR_CONDITIONING = 'air_conditioning'
    INTERNET = 'internet'
    FURNISHED = 'furnished'
    PARKING_MOTORCYCLE = 'parking_motorcycle'
    PARKING_CAR = 'parking_car'
    KITCHEN = 'kitchen'
    LAUNDRY = 'laundry'
    ACCESS_24H = 'access_24h'


class CoordinatePrecision(StrEnum):
    PROPERTY = 'property'
    ADDRESS = 'address'
    AREA = 'area'
    UNKNOWN = 'unknown'


class TravelMode(StrEnum):
    TRANSIT = 'transit'
    MOTORCYCLE = 'motorcycle'
    CAR = 'car'
    RIDE_HAILING = 'ride_hailing'
    BICYCLE = 'bicycle'
    WALK = 'walk'
    MIXED = 'mixed'


class RouteQuality(StrEnum):
    USER_ESTIMATE = 'user_estimate'
    NETWORK_ESTIMATE = 'network_estimate'
    SCHEDULE_ESTIMATE = 'schedule_estimate'
    TRIP_LOG = 'trip_log'


class Legs(StrEnum):
    OUTBOUND = 'outbound'
    RETURN = 'return'
    BOTH = 'both'


class Objective(StrEnum):
    RECURRING = 'recurring'
    HORIZON_AVERAGE = 'horizon_average'
    FASTEST_COMMUTE = 'fastest_commute'


class AcquisitionMode(StrEnum):
    MANUAL_ENTRY = 'manual_entry'
    LOCAL_IMPORT = 'local_import'
    OWNER_EXPORT = 'owner_export'
    PUBLIC_DATASET = 'public_dataset'
    DOCUMENTED_API = 'documented_api'
    AUTOMATED_FETCH = 'automated_fetch'


class Permission(StrEnum):
    ALLOWED = 'allowed'
    DENIED = 'denied'
    UNREVIEWED = 'unreviewed'


class PublicationScope(StrEnum):
    NONE = 'none'
    AGGREGATE_ONLY = 'aggregate_only'
    NORMALIZED_FACTS = 'normalized_facts'
    REDACTED_TEXT = 'redacted_text'


class EvidenceKind(StrEnum):
    TEXT_SPAN = 'text_span'
    STRUCTURED = 'structured'


class ClaimField(StrEnum):
    RENT_ORDINARY = 'rent_ordinary'
    RENT_PROMO = 'rent_promo'
    PROMO_MONTHS = 'promo_months'
    PROMO_ELIGIBILITY = 'promo_eligibility'
    BILLING_INTERVAL = 'billing_interval'
    MINIMUM_COMMITMENT = 'minimum_commitment'
    DEPOSIT = 'deposit'
    DEPOSIT_REFUNDABLE = 'deposit_refundable'
    ELECTRICITY_AMOUNT = 'electricity_amount'
    ELECTRICITY_BILLING = 'electricity_billing'
    ELECTRICITY_CAP_KWH = 'electricity_cap_kwh'
    WATER_AMOUNT = 'water_amount'
    WATER_BILLING = 'water_billing'
    INTERNET_AMOUNT = 'internet_amount'
    PARKING_AMOUNT = 'parking_amount'
    SERVICE_AMOUNT = 'service_amount'
    SETUP_FEE = 'setup_fee'
    OTHER_MONTHLY = 'other_monthly'
    FACILITY = 'facility'
    AVAILABILITY = 'availability'
    TRAVEL_MARKETING = 'travel_marketing'
    ROUNDTRIP_COST = 'roundtrip_cost'
    ROUNDTRIP_MINUTES = 'roundtrip_minutes'
    ACCESS_RESTRICTION = 'access_restriction'
    AVAILABLE_FROM = 'available_from'


class Unit(StrEnum):
    IDR = 'idr'
    IDR_PER_MONTH = 'idr_per_month'
    IDR_PER_YEAR = 'idr_per_year'
    IDR_PER_DAY = 'idr_per_day'
    IDR_PER_ROUNDTRIP = 'idr_per_roundtrip'
    RENT_MULTIPLE = 'rent_multiple'
    MONTHS = 'months'
    MINUTES = 'minutes'
    KWH = 'kwh'
    DATE = 'date'
    LABEL = 'label'
    BOOLEAN = 'boolean'
    UNSPECIFIED = 'unspecified'


class ValueBound(StrEnum):
    EXACT = 'exact'
    AT_LEAST = 'at_least'
    AT_MOST = 'at_most'


class ClaimMethod(StrEnum):
    RULE = 'rule'
    MODEL = 'model'
    MANUAL_ENTRY = 'manual_entry'
    STRUCTURED_IMPORT = 'structured_import'
    REVIEW = 'review'


class ResolutionStatus(StrEnum):
    CONFIRMED = 'confirmed'
    PROVISIONAL = 'provisional'
    UNRESOLVED = 'unresolved'


class AssumptionField(StrEnum):
    CHARGE_AMOUNT = 'charge.amount_idr'
    CHARGE_REFUNDABLE = 'charge.refundable'
    PROMO_ELIGIBILITY = 'charge.promo_eligibility'
    FACILITY_PRESENT = 'facility.present'
    BILLING_INTERVAL = 'offer.billing_interval_months'
    MINIMUM_COMMITMENT = 'offer.minimum_commitment_months'
    AVAILABILITY = 'offer.availability'
    OUTBOUND_MINUTES = 'route.outbound_minutes'
    RETURN_MINUTES = 'route.return_minutes'
    OUTBOUND_COST = 'route.outbound_cost_idr'
    RETURN_COST = 'route.return_cost_idr'


class AssessmentStatus(StrEnum):
    ELIGIBLE = 'eligible'
    REVIEW = 'review'
    EXCLUDED = 'excluded'


class GateName(StrEnum):
    RECURRING_BUDGET = 'recurring_budget'
    MOVE_IN_CASH = 'move_in_cash'
    COMMITMENT = 'commitment'
    FACILITY = 'facility'
    FRESHNESS = 'freshness'
    COMMUTE_TIME = 'commute_time'
    AVAILABILITY = 'availability'


class GateOutcome(StrEnum):
    PASS = 'pass'
    FAIL = 'fail'
    UNKNOWN = 'unknown'
    CONFLICT = 'conflict'
    DISABLED = 'disabled'


class ReasonCode(StrEnum):
    # A proven failure of an active gate.
    RECURRING_OVER_BUDGET = 'recurring_over_budget'
    MOVE_IN_OVER_LIMIT = 'move_in_over_limit'
    COMMITMENT_TOO_LONG = 'commitment_too_long'
    FACILITY_MISSING = 'facility_missing'
    EVIDENCE_STALE = 'evidence_stale'
    COMMUTE_TOO_LONG = 'commute_too_long'
    ADVERTISED_FULL = 'advertised_full'
    # Something unresolved.
    COST_UNKNOWN = 'cost_unknown'
    MOVE_IN_UNKNOWN = 'move_in_unknown'
    COMMITMENT_UNKNOWN = 'commitment_unknown'
    FACILITY_UNKNOWN = 'facility_unknown'
    FRESHNESS_UNKNOWN = 'freshness_unknown'
    COMMUTE_UNKNOWN = 'commute_unknown'
    AVAILABILITY_UNKNOWN = 'availability_unknown'
    CONFLICTING_EVIDENCE = 'conflicting_evidence'
    PROMO_ELIGIBILITY_UNKNOWN = 'promo_eligibility_unknown'
    REFUNDABILITY_UNKNOWN = 'refundability_unknown'
    COMMITMENT_BEYOND_STAY = 'commitment_beyond_stay'
    OBJECTIVE_MISSING = 'objective_missing'
    # Information only.
    PROMO_APPLIED = 'promo_applied'
    UPFRONT_PREPAYMENT = 'upfront_prepayment'
    ASSUMPTION_APPLIED = 'assumption_applied'


class ThresholdKind(StrEnum):
    SINGLE = 'single'
    COMBINED = 'combined'


class TieKind(StrEnum):
    CROSSING = 'crossing'
    PARALLEL = 'parallel'
    IDENTICAL = 'identical'
    UNRESOLVED = 'unresolved'


class Task(StrEnum):
    EXTRACT = 'extract'
    CLASSIFY = 'classify'
    SUMMARIZE = 'summarize'


class ClassificationField(StrEnum):
    ELECTRICITY = 'electricity'
    BATHROOM = 'bathroom'
    AVAILABILITY = 'availability'
    PRICE_KIND = 'price_kind'
    STATEMENT_CONFLICT = 'statement_conflict'


CLASSIFICATION_LABELS: dict[ClassificationField, tuple[str, ...]] = {
    ClassificationField.ELECTRICITY: ('included', 'separate', 'capped', 'conflicting', 'unknown'),
    ClassificationField.BATHROOM: ('private', 'shared', 'conflicting', 'unknown'),
    ClassificationField.AVAILABILITY: ('available', 'full', 'conflicting', 'unknown'),
    ClassificationField.PRICE_KIND: ('ordinary', 'promo', 'both', 'conflicting', 'unknown'),
    ClassificationField.STATEMENT_CONFLICT: ('consistent', 'conflicting', 'unknown'),
}


class WorkState(StrEnum):
    QUEUED = 'queued'
    RUNNING = 'running'
    SUCCEEDED = 'succeeded'
    RETRYABLE = 'retryable'
    INVALID = 'invalid'
    DENIED = 'denied'
    TERMINAL = 'terminal'


class Delivery(StrEnum):
    LOCAL = 'local'
    LIVE = 'live'
    CACHED_REPLAY = 'cached_replay'


class ErrorCategory(StrEnum):
    TIMEOUT = 'timeout'
    RATE_LIMITED = 'rate_limited'
    UNAUTHORIZED = 'unauthorized'
    UNAVAILABLE = 'unavailable'
    MALFORMED_OUTPUT = 'malformed_output'
    INVALID_CONFIDENCE = 'invalid_confidence'
    UNKNOWN_LABEL = 'unknown_label'
    SPAN_MISMATCH = 'span_mismatch'
    UNSUPPORTED_AMOUNT = 'unsupported_amount'
    CACHE_MISS = 'cache_miss'
    POLICY_DENIED = 'policy_denied'
    COST_LIMIT = 'cost_limit'
    INTERRUPTED = 'interrupted'
    INTERNAL = 'internal'


class Relationship(StrEnum):
    SAME_PROPERTY = 'same_property'
    SAME_ROOM_TYPE = 'same_room_type'
    SAME_OFFER = 'same_offer'
    DISTINCT = 'distinct'
    INSUFFICIENT_EVIDENCE = 'insufficient_evidence'


class ResolutionDecision(StrEnum):
    MERGE = 'merge'
    SPLIT = 'split'
    KEEP_SEPARATE = 'keep_separate'
    DEFER = 'defer'


class ReviewAction(StrEnum):
    ACCEPT = 'accept'
    CORRECT = 'correct'
    DEFER = 'defer'
    MARK_CONFLICTING = 'mark_conflicting'


class SightingOutcome(StrEnum):
    CREATED = 'created'
    UNCHANGED = 'unchanged'
    NEW_VERSION = 'new_version'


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


# --- Scenario -------------------------------------------------------------

def _assumed_value_error(field: AssumptionField, value: Any) -> str | None:
    kinds: dict[AssumptionField, type[StrEnum]] = {
        AssumptionField.CHARGE_REFUNDABLE: Refundability,
        AssumptionField.PROMO_ELIGIBILITY: PromoEligibility,
        AssumptionField.AVAILABILITY: AvailabilityState,
    }
    if field == AssumptionField.FACILITY_PRESENT:
        return None if type(value) is bool else 'must be true or false'
    if field in kinds:
        choices = [c for c in kinds[field] if c not in ('unknown', 'not_applicable')]
        return None if value in choices else 'must be one of: ' + ', '.join(choices)
    low = 1 if field in (AssumptionField.BILLING_INTERVAL, AssumptionField.MINIMUM_COMMITMENT) else 0
    return None if type(value) is int and value >= low else f'must be an integer of at least {low}'


def _assumption_key_error(field: AssumptionField, key: str | None) -> str | None:
    if field == AssumptionField.FACILITY_PRESENT:
        return None if key in tuple(Facility) else 'must name a facility'
    if field.startswith('charge.'):
        return None if key is not None else 'must name a charge category or charge_id'
    return None if key is None else 'is not used for this field'


@dataclass(frozen=True, slots=True, kw_only=True)
class Assumption(Record):
    """A renter's value for one field. It never changes the stored observation.

    With ``offer_id`` it replaces the value for that offer. With ``offer_id`` null it
    only fills values that are unresolved. ``key`` is a charge category or charge_id
    for ``charge.*`` and a facility for ``facility.present``.
    """

    assumption_id: str
    offer_id: str | None
    field: AssumptionField
    key: str | None
    value: Scalar
    created_at: datetime
    note: str | None = None

    def _check(self) -> Iterator[FieldError]:
        problem = _assumption_key_error(self.field, self.key)
        if problem:
            yield FieldError('key', 'invalid_key', problem)
        problem = _assumed_value_error(self.field, self.value)
        if problem:
            yield FieldError('value', 'invalid_value', problem)


@dataclass(frozen=True, slots=True, kw_only=True)
class UncertaintyRange(Record):
    """A plausible range for a sensitivity grid. It has no probability attached."""

    offer_id: str | None
    field: AssumptionField
    key: str | None
    low: Count
    high: Count
    provenance: str

    def _check(self) -> Iterator[FieldError]:
        problem = _assumption_key_error(self.field, self.key)
        if problem:
            yield FieldError('key', 'invalid_key', problem)
        for name in ('low', 'high'):
            problem = _assumed_value_error(self.field, getattr(self, name))
            if problem:
                yield FieldError(name, 'invalid_value', problem)
        if self.high < self.low:
            yield FieldError('high', 'invalid_range', 'must not be below low')


@dataclass(frozen=True, slots=True, kw_only=True)
class Destination(Record):
    destination_id: str
    label: str
    location: Location | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Scenario(Record):
    """One renter's question. A null limit switches that gate off."""

    contract_version: str
    scenario_id: str
    version: Positive
    data_kind: DataKind
    as_of: datetime
    stay_months: Annotated[int, _Range(1, 120)]
    office_days_per_month: OfficeDays
    destination: Destination
    mode: TravelMode
    recurring_budget_idr: Idr | None
    move_in_limit_idr: Idr | None
    max_roundtrip_minutes: Count | None
    must_have: tuple[Facility, ...] = ()
    objective: Objective = Objective.RECURRING
    office_days_by_month: tuple[OfficeDays, ...] | None = None
    move_in_date: date | None = None
    max_commitment_months: Positive | None = None
    max_evidence_age_days: Count | None = None
    require_advertised_available: bool = False
    required_charges: tuple[ChargeCategory, ...] = (
        ChargeCategory.RENT, ChargeCategory.DEPOSIT, ChargeCategory.ELECTRICITY, ChargeCategory.OTHER)
    assumptions: tuple[Assumption, ...] = ()
    uncertainty: tuple[UncertaintyRange, ...] = ()

    @property
    def schedule(self) -> tuple[int, ...]:
        """Office days for each month of the stay."""
        return self.office_days_by_month or (self.office_days_per_month,) * self.stay_months

    @property
    def scenario_hash(self) -> str:
        return text_digest(self.to_json())

    def _check(self) -> Iterator[FieldError]:
        if self.contract_version != CONTRACT_VERSION:
            yield FieldError('contract_version', 'unsupported_version', f'must be {CONTRACT_VERSION}')
        if self.office_days_by_month is not None and len(self.office_days_by_month) != self.stay_months:
            yield FieldError('office_days_by_month', 'wrong_length', 'needs one count for each month of the stay')
        elif self.move_in_date is not None:
            for i, days in enumerate(self.schedule):
                years, month = divmod(self.move_in_date.month - 1 + i, 12)
                if days > calendar.monthrange(self.move_in_date.year + years, month + 1)[1]:
                    path = 'office_days_per_month' if self.office_days_by_month is None else f'office_days_by_month[{i}]'
                    yield FieldError(path, 'out_of_range', f'is more than the days in month {i + 1} of the stay')
                    break
        if ChargeCategory.RENT not in self.required_charges:
            yield FieldError('required_charges', 'required', 'must include rent')
        yield from _duplicates('assumptions', 'assumption_id', [a.assumption_id for a in self.assumptions])
        seen: set[tuple[str | None, str, str | None]] = set()
        for i, item in enumerate(self.assumptions):
            target = (item.offer_id, item.field, item.key)
            if target in seen:
                yield FieldError(f'assumptions[{i}]', 'duplicate_target', 'another assumption sets the same value')
            seen.add(target)


# --- Comparison result ----------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class Reason(Record):
    """``message`` is ready to display in Indonesian. ``item`` is a charge category or facility."""

    code: ReasonCode
    message: str
    gate: GateName | None = None
    item: str | None = None
    amount_idr: Idr | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GateResult(Record):
    """``observed`` and ``limit`` are in the gate's unit: IDR, months, days or minutes."""

    gate: GateName
    outcome: GateOutcome
    item: str | None = None
    observed: Count | None = None
    limit: Count | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerLine(Record):
    """One amount with its origin. Null is unknown. ``charge_id`` null is travel."""

    category: str
    amount_idr: Idr | None
    status: EvidenceStatus
    formula: str
    charge_id: str | None = None
    claim_ids: tuple[str, ...] = ()
    assumption_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerMonth(Record):
    month: Positive
    office_days: OfficeDays
    expense_idr: Idr | None
    expense_known_min_idr: Idr
    cash_out_idr: Idr | None
    lines: tuple[LedgerLine, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Commute(Record):
    """Straight-line distance is context only and never satisfies the time gate."""

    route_id: str | None
    mode: TravelMode
    quality: RouteQuality | None
    roundtrip_minutes: Count | None
    roundtrip_cost_idr: Idr | None
    monthly_minutes: Count | None
    monthly_cost_idr: Idr | None
    straight_line_km: Annotated[float, _Range(0)] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class UnknownCost(Record):
    """An unresolved cost. ``item`` is a charge_id, a missing category, or "travel"."""

    item: str
    category: str
    cadence: Cadence
    status: EvidenceStatus
    min_idr: Idr | None = None
    max_idr: Idr | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class NextQuestion(Record):
    item: str
    action: str
    question: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Assessment(Record):
    scenario_hash: str
    offer_id: str
    offer_version: Positive
    status: AssessmentStatus
    recurring_idr: Idr | None
    recurring_known_min_idr: Idr
    due_at_signing_idr: Idr | None
    due_at_signing_known_min_idr: Idr
    stay_months: Positive
    horizon_total_idr: Idr | None
    horizon_known_min_idr: Idr
    horizon_average_idr: Idr | None
    refundable_deposit_idr: Idr | None
    beyond_stay_idr: Idr | None
    commitment_months: Positive | None
    commute: Commute
    ordinary_lines: tuple[LedgerLine, ...]
    signing_lines: tuple[LedgerLine, ...]
    months: tuple[LedgerMonth, ...]
    gates: tuple[GateResult, ...]
    reasons: tuple[Reason, ...]
    flags: tuple[Reason, ...]
    unknown_costs: tuple[UnknownCost, ...]
    budget_threshold_idr: Idr | None
    budget_threshold_kind: ThresholdKind | None
    budget_threshold_text: str | None
    next_question: NextQuestion | None
    claim_ids: tuple[str, ...]
    assumption_ids: tuple[str, ...]
    service_versions: dict[str, str]

    def _check(self) -> Iterator[FieldError]:
        if self.status != AssessmentStatus.ELIGIBLE and not self.reasons:
            yield FieldError('reasons', 'empty', f'{self.status} needs at least one reason')
        for total, known in (('recurring_idr', self.recurring_known_min_idr),
                             ('due_at_signing_idr', self.due_at_signing_known_min_idr),
                             ('horizon_total_idr', self.horizon_known_min_idr)):
            value = getattr(self, total)
            if value is not None and value != known:
                yield FieldError(total, 'inconsistent_total', 'an exact total must equal its known minimum')
        parts = (self.budget_threshold_idr, self.budget_threshold_kind, self.budget_threshold_text)
        if any(p is None for p in parts) and any(p is not None for p in parts):
            yield FieldError('budget_threshold_idr', 'inconsistent_threshold', 'amount, kind and text go together')
        if self.budget_threshold_idr is not None and self.recurring_idr is not None:
            yield FieldError('budget_threshold_idr', 'inconsistent_threshold', 'is only for an unknown recurring cost')


@dataclass(frozen=True, slots=True, kw_only=True)
class Dominance(Record):
    """``by_offer_id`` is no worse on both measures and better on at least one."""

    offer_id: str
    by_offer_id: str
    saves_idr: Idr
    saves_minutes: Count


@dataclass(frozen=True, slots=True, kw_only=True)
class ComparisonResult(Record):
    """The ``compare`` output. Every input offer is in exactly one of the four groups."""

    contract_version: str
    data_kind: DataKind
    scenario_id: str
    scenario_hash: str
    objective: Objective
    eligible: tuple[Assessment, ...]
    unranked: tuple[Assessment, ...]
    review: tuple[Assessment, ...]
    excluded: tuple[Assessment, ...]
    pareto_offer_ids: tuple[str, ...]
    dominated: tuple[Dominance, ...]
    assumptions_applied: tuple[Assumption, ...]

    def _check(self) -> Iterator[FieldError]:
        seen: set[str] = set()
        for group, status in (('eligible', AssessmentStatus.ELIGIBLE), ('unranked', AssessmentStatus.ELIGIBLE),
                              ('review', AssessmentStatus.REVIEW), ('excluded', AssessmentStatus.EXCLUDED)):
            for i, item in enumerate(getattr(self, group)):
                path = f'{group}[{i}]'
                if item.status != status:
                    yield FieldError(f'{path}.status', 'status_mismatch', f'must be {status}')
                if item.offer_id in seen:
                    yield FieldError(f'{path}.offer_id', 'duplicate_id', 'appears more than once')
                if item.scenario_hash != self.scenario_hash:
                    yield FieldError(f'{path}.scenario_hash', 'version_mismatch', 'must equal the result hash')
                seen.add(item.offer_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class CostThreshold(Record):
    """Largest unknown cost that fits (``inclusive``) or the tie to stay below (not inclusive)."""

    offer_id: str
    against_offer_id: str | None
    kind: ThresholdKind
    items: Annotated[tuple[str, ...], _NonEmpty()]
    amount_idr: Idr
    inclusive: bool
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class AttendanceTie(Record):
    """Office days per month at which two offers cost the same, as an exact fraction."""

    objective: Objective
    left_offer_id: str
    right_offer_id: str
    kind: TieKind
    days_numerator: int | None = None
    days_denominator: Positive | None = None
    in_range: bool = False
    cheaper_below: str | None = None
    cheaper_above: str | None = None

    @property
    def days(self) -> Fraction | None:
        if self.days_numerator is None or self.days_denominator is None:
            return None
        return Fraction(self.days_numerator, self.days_denominator)

    def _check(self) -> Iterator[FieldError]:
        if (self.kind == TieKind.CROSSING) != (self.days is not None):
            yield FieldError('days_numerator', 'status_mismatch', 'is required for a crossing and only then')


@dataclass(frozen=True, slots=True, kw_only=True)
class SensitivityPoint(Record):
    office_days_per_month: OfficeDays
    assumptions: tuple[Assumption, ...]
    recurring_idr: dict[str, Idr | None]
    eligible: tuple[str, ...]
    unranked: tuple[str, ...]
    review: tuple[str, ...]
    excluded: tuple[str, ...]


# --- Evidence tasks -------------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderInfo(Record):
    provider: str
    model: str | None
    model_version: str | None
    endpoint: str | None
    prompt_version: str
    prompt_digest: Digest
    schema_digest: Digest
    settings: dict[str, Scalar]


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskRequest(Record):
    """Input of one evidence task. Extract and classify read ``text``; summarize reads ``claims``."""

    task: Task
    input_id: str
    policy_scope: str
    text: RedactedText | None = None
    claims: tuple[Claim, ...] = ()
    fields: tuple[ClaimField, ...] = ()
    questions: tuple[ClassificationField, ...] = ()

    @property
    def input_digest(self) -> str:
        return text_digest(canonical_json({
            'text': self.text.sha256 if self.text else None,
            'claims': [c.to_dict() for c in self.claims],
            'fields': list(self.fields), 'questions': list(self.questions)}))

    def _check(self) -> Iterator[FieldError]:
        if self.task == Task.SUMMARIZE:
            needed, banned = ('claims',), ('text', 'fields', 'questions')
        elif self.task == Task.EXTRACT:
            needed, banned = ('text', 'fields'), ('claims', 'questions')
        else:
            needed, banned = ('text', 'questions'), ('claims', 'fields')
        for name in needed:
            if not getattr(self, name):
                yield FieldError(name, 'required', f'is required for {self.task}')
        for name in banned:
            if getattr(self, name):
                yield FieldError(name, 'invalid_value', f'is not used for {self.task}')


def replay_key(request: TaskRequest, provider: ProviderInfo) -> str:
    """Cache key: input, task, policy scope and the full provider configuration."""
    return text_digest(canonical_json({
        'task': request.task, 'input_digest': request.input_digest,
        'policy_scope': request.policy_scope, 'provider': provider.to_dict()}))


@dataclass(frozen=True, slots=True, kw_only=True)
class Classification(Record):
    field: ClassificationField
    label: str
    confidence: Probability | None
    probabilities: dict[str, Probability] | None
    review_required: bool
    evidence_ref: EvidenceRef | None = None

    def _check(self) -> Iterator[FieldError]:
        labels = CLASSIFICATION_LABELS[self.field]
        if self.label not in labels:
            yield FieldError('label', 'unknown_value', 'must be one of: ' + ', '.join(labels))
        if self.label in ('unknown', 'conflicting') and not self.review_required:
            yield FieldError('review_required', 'status_mismatch', f'must be true for {self.label}')
        if self.probabilities is not None:
            if not set(self.probabilities) <= set(labels) or self.label not in self.probabilities:
                yield FieldError('probabilities', 'unknown_value', 'keys must be labels and include the chosen one')
            elif abs(sum(self.probabilities.values()) - 1) > 0.03:
                yield FieldError('probabilities', 'invalid_distribution', 'must sum to one')


@dataclass(frozen=True, slots=True, kw_only=True)
class Summary(Record):
    text: str
    claim_ids: Annotated[tuple[str, ...], _NonEmpty()]
    from_template: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Usage(Record):
    """Null is not reported. A local rule costs 0 with cost_basis "local"."""

    input_tokens: Count | None
    output_tokens: Count | None
    cost: Cost | None
    currency: Annotated[str, _Pattern(r'[A-Z]{3}', 'must be a three-letter currency code')] | None
    cost_basis: str | None
    billing_uncertain: bool = False

    def _check(self) -> Iterator[FieldError]:
        if self.cost is not None:
            for name in ('currency', 'cost_basis'):
                if getattr(self, name) is None:
                    yield FieldError(name, 'required', 'is required with a cost')


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderError(Record):
    category: ErrorCategory
    message: str
    http_status: Annotated[int, _Range(100, 599)] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class EvidenceResult(Record):
    """Envelope returned by every provider, whether it succeeded or not."""

    contract_version: str
    task: Task
    input_id: str
    input_digest: Digest
    replay_key: Digest
    provider: ProviderInfo
    status: WorkState
    delivery: Delivery
    attempts: Count
    started_at: datetime
    elapsed_ms: Count
    usage: Usage
    claims: tuple[Claim, ...] = ()
    classifications: tuple[Classification, ...] = ()
    summary: Summary | None = None
    review_required: bool = False
    raw_artifact_ref: str | None = None
    error: ProviderError | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.contract_version != CONTRACT_VERSION:
            yield FieldError('contract_version', 'unsupported_version', f'must be {CONTRACT_VERSION}')
        succeeded = self.status == WorkState.SUCCEEDED
        if self.status in (WorkState.QUEUED, WorkState.RUNNING):
            yield FieldError('status', 'invalid_value', 'a result must be finished')
        elif succeeded == (self.error is not None):
            yield FieldError('error', 'status_mismatch', 'is required unless the task succeeded')
        if self.status == WorkState.INVALID and not self.review_required:
            yield FieldError('review_required', 'status_mismatch', 'must be true for invalid output')
        own = {Task.EXTRACT: 'claims', Task.CLASSIFY: 'classifications', Task.SUMMARIZE: 'summary'}[self.task]
        for name in ('claims', 'classifications', 'summary'):
            if getattr(self, name) and (name != own or not succeeded):
                yield FieldError(name, 'invalid_value', 'only a successful result carries its own task output')
        # No claims is a valid answer; no labels or summary is not.
        if succeeded and self.task != Task.EXTRACT and not getattr(self, own):
            yield FieldError(own, 'required', f'is required for a successful {self.task}')


class Provider(Protocol):
    """One evidence provider. ``run`` returns failures in the envelope instead of raising."""

    def info(self, task: Task) -> ProviderInfo: ...

    def run(self, request: TaskRequest) -> EvidenceResult: ...


# --- Review, resolution and runs ------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewDecision(Record):
    """Append-only. ``claim_version`` is the version the reviewer saw; the first is 1."""

    decision_id: str
    claim_id: str
    claim_version: Positive
    action: ReviewAction
    before_value: Scalar | None
    after_value: Scalar | None
    reason: str
    reviewer: str
    decided_at: datetime
    evidence_ref: EvidenceRef | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.action == ReviewAction.CORRECT and self.after_value is None:
            yield FieldError('after_value', 'required', 'is required for a correction')
        if self.action != ReviewAction.CORRECT and self.after_value != self.before_value:
            yield FieldError('after_value', 'invalid_value', 'may differ from before_value only for a correction')


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolutionEdge(Record):
    """One decision about two observations. A later edge supersedes, never overwrites."""

    edge_id: str
    left_observation_id: str
    right_observation_id: str
    features: dict[str, Scalar]
    score: Probability | None
    relationship: Relationship
    decision: ResolutionDecision
    rationale: str
    model_version: str
    decided_at: datetime
    reviewer: str | None = None
    supersedes: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.left_observation_id >= self.right_observation_id:
            yield FieldError('right_observation_id', 'invalid_pair', 'must sort after left_observation_id')
        if self.decision == ResolutionDecision.MERGE and self.relationship in (
                Relationship.DISTINCT, Relationship.INSUFFICIENT_EVIDENCE):
            yield FieldError('decision', 'status_mismatch', f'cannot merge a pair marked {self.relationship}')


@dataclass(frozen=True, slots=True, kw_only=True)
class Run(Record):
    run_id: str
    code_sha: str
    input_manifest_digest: Digest
    data_kind: DataKind
    task: str
    provider: ProviderInfo | None
    started_at: datetime
    attempts: Count
    elapsed_ms: Count
    usage: Usage
    counts: dict[str, Count]
    output_refs: tuple[str, ...]
    status: WorkState
    error_category: ErrorCategory | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkItem(Record):
    run_id: str
    key: str
    state: WorkState
    attempts: Count
    lease_expires_at: datetime | None = None
    error_category: ErrorCategory | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Sighting(Record):
    offer_id: str
    version: Positive
    outcome: SightingOutcome
    observation_added: bool


class Store(Protocol):
    """Local persistence. docs/CONTRACTS.md states the behavior of each method."""

    def __enter__(self) -> Self: ...
    def __exit__(self, *exc: object) -> None: ...
    def close(self) -> None: ...
    def schema_version(self) -> int: ...

    def put_policy(self, policy: SourcePolicy) -> None: ...
    def get_policy(self, source_id: str) -> SourcePolicy | None: ...

    def record_sighting(self, bundle: OfferBundle) -> Sighting: ...
    def get_offer(self, offer_id: str, version: int | None = None) -> OfferBundle | None: ...
    def list_offers(self, *, data_kind: DataKind | None = None) -> tuple[OfferBundle, ...]: ...
    def offer_history(self, offer_id: str) -> tuple[OfferBundle, ...]: ...
    def purge_observation(self, observation_id: str) -> dict[str, int]: ...

    def save_scenario(self, scenario: Scenario) -> None: ...
    def get_scenario(self, scenario_id: str, version: int | None = None) -> Scenario | None: ...
    def set_override(self, scenario_id: str, assumption: Assumption) -> None: ...
    def reset_override(self, scenario_id: str, assumption_id: str, *, at: datetime) -> bool: ...
    def list_overrides(self, scenario_id: str) -> tuple[Assumption, ...]: ...

    def claim_version(self, claim_id: str) -> int: ...
    def add_review(self, decision: ReviewDecision) -> int: ...
    def list_reviews(self, claim_id: str) -> tuple[ReviewDecision, ...]: ...

    def add_edge(self, edge: ResolutionEdge) -> None: ...
    def list_edges(self, *, include_superseded: bool = False) -> tuple[ResolutionEdge, ...]: ...

    def save_run(self, run: Run) -> None: ...
    def get_run(self, run_id: str) -> Run | None: ...
    def enqueue_work(self, run_id: str, keys: Sequence[str]) -> int: ...
    def claim_work(self, run_id: str, *, now: datetime, lease_seconds: int) -> WorkItem | None: ...
    def finish_work(self, run_id: str, key: str, state: WorkState,
                    error_category: ErrorCategory | None = None) -> None: ...
    def list_work(self, run_id: str) -> tuple[WorkItem, ...]: ...

    def put_replay(self, result: EvidenceResult) -> None: ...
    def get_replay(self, key: str) -> EvidenceResult: ...


# --- Evaluation report ----------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class Metric(Record):
    """``value`` null means unavailable, and ``unavailable_reason`` says why."""

    name: str
    value: Decimal | None
    unit: str
    numerator: int | None
    denominator: Count | None
    groups: Count | None = None
    ci_low: Decimal | None = None
    ci_high: Decimal | None = None
    unavailable_reason: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if (self.value is None) != (self.unavailable_reason is not None):
            yield FieldError('unavailable_reason', 'status_mismatch', 'is required without a value and only then')
        if self.value is not None and self.denominator == 0:
            yield FieldError('value', 'zero_denominator', 'must be null when the denominator is zero')
        if (self.ci_low is None) != (self.ci_high is None):
            yield FieldError('ci_low', 'invalid_range', 'give both interval ends or neither')


@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationReport(Record):
    contract_version: str
    manifest_id: str
    manifest_digest: Digest
    data_kind: DataKind
    label: str
    metrics: tuple[Metric, ...]
    tables: dict[str, str]
    charts: dict[str, str]
    limitations: tuple[str, ...]


# --- File boundary --------------------------------------------------------

def parse_offers(text: str) -> tuple[OfferBundle, ...]:
    """Read JSONL. Errors from every line are reported with paths such as ``line[2].offer.version``."""
    offers: list[OfferBundle] = []
    errors: list[FieldError] = []
    seen: dict[str, int] = {}
    # Not splitlines(): U+2028 and similar are legal inside JSON strings.
    for number, line in enumerate(text.split('\n'), 1):
        if not line.strip():
            continue
        path = f'line[{number}]'
        try:
            bundle = OfferBundle.from_json(line)
        except ContractError as error:
            errors.extend(error.under(path))
            continue
        if bundle.offer_id in seen:
            errors.append(FieldError(f'{path}.offer.offer_id', 'duplicate_id',
                                     f'already used on line {seen[bundle.offer_id]}'))
        seen.setdefault(bundle.offer_id, number)
        offers.append(bundle)
    if errors:
        raise ContractError(errors)
    return tuple(offers)


def read_offers(path: Path) -> tuple[OfferBundle, ...]:
    return parse_offers(path.read_text(encoding='utf-8-sig'))


def read_scenario(path: Path) -> Scenario:
    return Scenario.from_json(path.read_text(encoding='utf-8-sig'))
