"""Enumerations shared by contract records."""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    'CLASSIFICATION_LABELS', 'AcquisitionMode', 'AssessmentStatus', 'AssumptionField', 'AvailabilityState',
    'Cadence', 'ChargeCategory', 'ClaimField', 'ClaimMethod', 'ClassificationField', 'CoordinatePrecision',
    'DataKind', 'Delivery', 'DueAt', 'ErrorCategory', 'EvidenceKind', 'EvidenceStatus', 'Facility',
    'GateName', 'GateOutcome', 'Legs', 'Objective', 'Permission', 'PromoEligibility', 'PublicationScope',
    'ReasonCode', 'Refundability', 'Relationship', 'ResolutionDecision', 'ResolutionStatus',
    'ReviewAction', 'RouteQuality', 'SightingOutcome', 'Task', 'ThresholdKind', 'TieKind',
    'Treatment', 'TravelMode', 'Unit', 'ValueBound', 'WorkState',
]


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

