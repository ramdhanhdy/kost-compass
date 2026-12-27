"""Importer column definitions, typed row reader and plan records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ...contracts import ChargeCategory, ClaimField, FieldError, OfferBundle, SourcePolicy, TravelMode, Treatment
from ..policy import USER_SOURCE

MAX_BYTES = 2_000_000
MAX_ROWS = 2_000
PARSER_VERSION = 'ingest-1'

__all__ = [
    'COLUMNS', 'MAX_BYTES', 'MAX_ROWS', 'PARSER_VERSION', 'Duplicate', 'ImportPlan',
]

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

