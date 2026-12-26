"""Findings and provider answers to contract claims and classifications.

A model only points at text. Values are read from the text here, so a provider
cannot put a number into a claim that the listing does not state.
"""

from __future__ import annotations

import math
import re
from typing import NamedTuple

from kost_compass.contracts import (CLASSIFICATION_LABELS, Classification, ClassificationField,
                                    Claim, ClaimField, ClaimMethod, ErrorCategory,
                                    EvidenceKind, EvidenceRef, EvidenceStatus, RedactedText,
                                    TaskRequest, Unit, ValueBound)

from ..idr import MONEY, amount_idr
from ..rules import extract
from ..spans import CONFLICTING, Finding, sentence_bounds
from .base import Failure, claim_id

MONEY_FIELDS = frozenset({
    ClaimField.RENT_ORDINARY, ClaimField.RENT_PROMO, ClaimField.DEPOSIT,
    ClaimField.ELECTRICITY_AMOUNT, ClaimField.WATER_AMOUNT, ClaimField.INTERNET_AMOUNT,
    ClaimField.PARKING_AMOUNT, ClaimField.SERVICE_AMOUNT, ClaimField.SETUP_FEE,
    ClaimField.OTHER_MONTHLY, ClaimField.ROUNDTRIP_COST,
})

_PERIOD_UNITS = {'month': Unit.IDR_PER_MONTH, 'year': Unit.IDR_PER_YEAR, 'day': Unit.IDR_PER_DAY}
_CHARGES = {
    'listrik': ClaimField.ELECTRICITY_AMOUNT, 'token': ClaimField.ELECTRICITY_AMOUNT,
    'air': ClaimField.WATER_AMOUNT, 'wifi': ClaimField.INTERNET_AMOUNT,
    'internet': ClaimField.INTERNET_AMOUNT, 'parkir': ClaimField.PARKING_AMOUNT,
    'admin': ClaimField.SETUP_FEE, 'administrasi': ClaimField.SETUP_FEE,
}
_DEFAULT_UNITS = {
    ClaimField.PROMO_MONTHS: Unit.MONTHS, ClaimField.BILLING_INTERVAL: Unit.MONTHS,
    ClaimField.MINIMUM_COMMITMENT: Unit.MONTHS, ClaimField.DEPOSIT_REFUNDABLE: Unit.BOOLEAN,
    ClaimField.FACILITY: Unit.BOOLEAN, ClaimField.ELECTRICITY_CAP_KWH: Unit.KWH,
    ClaimField.TRAVEL_MARKETING: Unit.UNSPECIFIED, ClaimField.ROUNDTRIP_MINUTES: Unit.MINUTES,
    ClaimField.AVAILABLE_FROM: Unit.DATE,
}
_COMMITMENT = re.compile(
    r'\bmin(?:imal|imum)?\.?\s*(?:sewa|kontrak|ngekos)?\s*(\d{1,2})\s*(bulan|bln|tahun|thn)\b', re.I)
_PROMO_MONTHS = re.compile(r'\b(\d{1,2})\s*(?:bulan|bln)\b', re.I)

LABEL_ALIASES = {'excluded': 'separate'}


class _Spec(NamedTuple):
    field: ClaimField
    value: int | str | bool | None
    unit: Unit
    status: EvidenceStatus
    bound: ValueBound = ValueBound.EXACT


def _status(item: Finding, value: object) -> EvidenceStatus:
    if item.status == CONFLICTING:
        return EvidenceStatus.CONFLICTING
    return EvidenceStatus.UNKNOWN if value is None else EvidenceStatus.OBSERVED


def _specs(text: str, item: Finding, findings: list[Finding]) -> list[_Spec]:
    def spec(field, value, unit, bound=ValueBound.EXACT, status=None):
        return _Spec(field, value, unit, status or _status(item, value), bound)

    name = item.field
    if name == 'price':
        field = ClaimField.RENT_PROMO if item.kind == 'promo' else ClaimField.RENT_ORDINARY
        specs = [spec(field, item.value, _PERIOD_UNITS.get(item.period, Unit.IDR),
                      ValueBound.AT_LEAST if item.kind == 'lower_bound' else ValueBound.EXACT)]
        if item.promo_months:
            specs.append(spec(ClaimField.PROMO_MONTHS, item.promo_months, Unit.MONTHS))
        if item.period == 'multi_month':
            specs.append(spec(ClaimField.BILLING_INTERVAL, item.period_months, Unit.MONTHS))
        return specs
    if name == 'other_charge':
        if item.label == 'denda':  # a penalty is a condition, not a cost of living there
            return [spec(ClaimField.ACCESS_RESTRICTION, 'penalty', Unit.LABEL)]
        field = _CHARGES.get(item.label) or (
            ClaimField.OTHER_MONTHLY if item.period == 'month' else ClaimField.SERVICE_AMOUNT)
        return [spec(field, item.value, _PERIOD_UNITS.get(item.period, Unit.IDR))]
    if name == 'deposit':
        # A multiple of rent stays a multiple: its rupiah value is derived, not quoted.
        if item.multiple is not None:
            specs = [spec(ClaimField.DEPOSIT, item.multiple, Unit.RENT_MULTIPLE)]
        else:
            specs = [spec(ClaimField.DEPOSIT, item.value, Unit.IDR)]
        if item.refundable is not None:
            specs.append(spec(ClaimField.DEPOSIT_REFUNDABLE, item.refundable, Unit.BOOLEAN))
        return specs
    if name == 'payment_terms':
        left, right = sentence_bounds(text, item.start, item.end)
        yearly = any(o.field == 'price' and o.period == 'year' and left <= o.start < right
                     for o in findings)
        value = 12 if yearly else None
        status = EvidenceStatus.INFERRED if yearly else EvidenceStatus.UNKNOWN
        return [spec(ClaimField.BILLING_INTERVAL, value, Unit.MONTHS, status=status),
                spec(ClaimField.MINIMUM_COMMITMENT, value, Unit.MONTHS, status=status)]
    if name in ('electricity', 'water'):
        field = ClaimField.ELECTRICITY_BILLING if name == 'electricity' else ClaimField.WATER_BILLING
        specs = [spec(field, item.value, Unit.LABEL)]
        if name == 'electricity' and item.cap_kwh is not None:
            specs.append(spec(ClaimField.ELECTRICITY_CAP_KWH, item.cap_kwh, Unit.KWH))
        return specs
    if name == 'bathroom':
        private = None if item.value is None else item.value == 'inside'
        return [spec(ClaimField.FACILITY, private, Unit.BOOLEAN)]
    if name == 'vacancy':
        return [spec(ClaimField.AVAILABILITY, item.value, Unit.LABEL)]
    if name == 'waitlist':
        return [spec(ClaimField.ACCESS_RESTRICTION, 'waitlist', Unit.LABEL)]
    if name == 'distance_claim':
        unit = Unit.MINUTES if item.unit == 'minutes' else Unit.UNSPECIFIED
        return [spec(ClaimField.TRAVEL_MARKETING, item.value, unit)]
    return []


def _claim(request: TaskRequest, spec: _Spec, start: int, end: int, *, scope: str | None,
           method: ClaimMethod, confidence: float | None = None,
           model_run_id: str | None = None) -> Claim:
    text: RedactedText = request.text
    quote = text.text[start:end]
    return Claim(
        claim_id=claim_id(text.observation_id, spec.field, start, end),
        observation_id=text.observation_id,
        # No offer or room is resolved yet; the caller rebinds the subject.
        subject_id=text.observation_id, field=spec.field, raw_value=quote,
        normalized_value=spec.value, unit=spec.unit, status=spec.status, bound=spec.bound,
        evidence_ref=EvidenceRef(kind=EvidenceKind.TEXT_SPAN, sha256=text.sha256,
                                 text_id=text.text_id, start=start, end=end, quote=quote),
        method=method, scope_label=scope, confidence=confidence, model_run_id=model_run_id)


def rule_claims(request: TaskRequest) -> tuple[Claim, ...]:
    text = request.text.text
    findings = extract(text)
    claims: dict[str, Claim] = {}
    for item in findings:
        for spec in _specs(text, item, findings):
            if spec.field in request.fields:
                claim = _claim(request, spec, item.start, item.end, scope=item.room,
                               method=ClaimMethod.RULE)
                claims.setdefault(claim.claim_id, claim)
    return tuple(claims.values())


# --- model answers ----------------------------------------------------------

def _malformed(message: str) -> Failure:
    return Failure(ErrorCategory.MALFORMED_OUTPUT, message)


def _confidence(value: object) -> float | None:
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise Failure(ErrorCategory.INVALID_CONFIDENCE, 'confidence must be between 0 and 1')
    return float(value)


def _align(text: str, item: dict) -> tuple[int, int]:
    """Offsets of a quoted span. Given offsets must match; without them the quote
    must occur exactly once."""
    quote, start, end = item.get('quote'), item.get('start'), item.get('end')
    if not isinstance(quote, str) or not quote.strip():
        raise _malformed('a claim needs a non-empty quote')
    if start is None:
        start = text.find(quote)
        if start < 0 or text.find(quote, start + 1) >= 0:
            raise Failure(ErrorCategory.SPAN_MISMATCH, 'quote is absent or not unique in the text')
    elif type(start) is not int or start < 0 or text[start:start + len(quote)] != quote:
        raise Failure(ErrorCategory.SPAN_MISMATCH, 'quote does not match the text at its offsets')
    if end is not None and end != start + len(quote):
        raise Failure(ErrorCategory.SPAN_MISMATCH, 'end offset does not match the quote')
    return start, start + len(quote)


def span_amounts(text: str, start: int, end: int) -> set[int]:
    """Rupiah amounts written completely inside ``text[start:end]``."""
    amounts = set()
    # Matching on the whole text keeps a span from cutting a number in half.
    for match in MONEY.finditer(text):
        if start <= match.start() and match.end() <= end:
            value = amount_idr(match['number'], match['suffix'], bool(match['currency']))
            if value is not None:
                amounts.add(value)
    return amounts


def _money_spec(field: ClaimField, candidates: list[_Spec], amounts: set[int]) -> _Spec:
    for spec in candidates:
        if spec.value is None:  # approximate or a range: the rules refuse to pick
            return spec
    for spec in candidates:
        if spec.unit != Unit.RENT_MULTIPLE and (spec.value in amounts or spec.value == 0):
            return spec
    if len(amounts) == 1:
        return _Spec(field, next(iter(amounts)), Unit.IDR, EvidenceStatus.OBSERVED)
    for spec in candidates:
        if spec.unit == Unit.RENT_MULTIPLE:
            return spec
    return _Spec(field, None, Unit.IDR, EvidenceStatus.UNKNOWN)


def _term_spec(field: ClaimField, candidates: list[_Spec], quote: str) -> _Spec:
    if candidates:
        first = candidates[0]
        if all(spec.value == first.value for spec in candidates):
            return first
    else:
        value = None
        if field == ClaimField.MINIMUM_COMMITMENT and (match := _COMMITMENT.search(quote)):
            value = int(match[1]) * (12 if match[2].lower() in ('tahun', 'thn') else 1)
        elif field == ClaimField.PROMO_MONTHS and (match := _PROMO_MONTHS.search(quote)):
            value = int(match[1])
        if value is not None:
            return _Spec(field, value, Unit.MONTHS, EvidenceStatus.OBSERVED)
    return _Spec(field, None, _DEFAULT_UNITS.get(field, Unit.LABEL), EvidenceStatus.UNKNOWN)


def model_claims(request: TaskRequest, items: object, model_run_id: str) -> tuple[Claim, ...]:
    """Claims from ``[{field, quote, start?, end?, value?, confidence?}]``."""
    if not isinstance(items, (list, tuple)):
        raise _malformed('claims must be a list')
    text = request.text.text
    findings = extract(text)
    claims: dict[str, Claim] = {}
    for item in items:
        if not isinstance(item, dict):
            raise _malformed('each claim must be an object')
        name = item.get('field')
        if name not in request.fields:
            raise Failure(ErrorCategory.UNKNOWN_LABEL, 'claim names a field that was not requested')
        field = ClaimField(name)
        start, end = _align(text, item)
        candidates, scope = [], None
        for found in findings:
            if found.start < end and start < found.end:
                matching = [s for s in _specs(text, found, findings) if s.field == field]
                if matching:
                    candidates += matching
                    scope = scope or found.room
        if field in MONEY_FIELDS:
            spec = _money_spec(field, candidates, span_amounts(text, start, end))
            stated = item.get('value')
            if stated is not None and (type(stated) is not int or stated != spec.value):
                raise Failure(ErrorCategory.UNSUPPORTED_AMOUNT,
                              'provider amount is not what the quoted text states')
        else:
            spec = _term_spec(field, candidates, text[start:end])
        claim = _claim(request, spec, start, end, scope=scope, method=ClaimMethod.MODEL,
                       confidence=_confidence(item.get('confidence')), model_run_id=model_run_id)
        claims.setdefault(claim.claim_id, claim)
    return tuple(claims.values())


def model_classifications(request: TaskRequest, answers: object,
                          threshold: float) -> tuple[Classification, ...]:
    """Classifications from ``{question: {label, confidence?, probabilities?}}``."""
    if not isinstance(answers, dict) or set(answers) != set(request.questions):
        raise _malformed('answers must cover exactly the requested questions')
    results = []
    for question in request.questions:
        answer = answers[question]
        if not isinstance(answer, dict):
            raise _malformed('each answer must be an object')
        allowed = CLASSIFICATION_LABELS[ClassificationField(question)]

        def label_of(raw: object) -> str:
            label = LABEL_ALIASES.get(raw, raw) if isinstance(raw, str) else None
            if label not in allowed:
                raise Failure(ErrorCategory.UNKNOWN_LABEL, f'unknown label for {question}')
            return label

        label = label_of(answer.get('label'))
        confidence = _confidence(answer.get('confidence'))
        probabilities = answer.get('probabilities')
        if probabilities is not None:
            if not isinstance(probabilities, dict):
                raise _malformed('probabilities must be an object')
            probabilities = {label_of(k): _confidence(v) for k, v in probabilities.items()}
            if (label not in probabilities or None in probabilities.values()
                    or abs(sum(probabilities.values()) - 1) > 0.03):
                raise Failure(ErrorCategory.INVALID_CONFIDENCE, 'probabilities are not a distribution')
        results.append(Classification(
            field=question, label=label, confidence=confidence, probabilities=probabilities,
            review_required=(label in ('unknown', 'conflicting')
                             or (confidence is not None and confidence < threshold))))
    return tuple(results)
