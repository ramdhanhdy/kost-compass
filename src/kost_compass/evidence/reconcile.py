"""Claim verification, untrusted-text detection and reconciliation."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date

from kost_compass.contracts import (Claim, ClaimField, ContractError, ErrorCategory,
                                    EvidenceStatus, Summary, TaskRequest, Unit, ValueBound,
                                    verify_span)

from .idr import MONEY, amount_idr, is_grouped
from .providers.normalize import MONEY_FIELDS, span_amounts

_MONEY_UNITS = (Unit.IDR, Unit.IDR_PER_MONTH, Unit.IDR_PER_YEAR, Unit.IDR_PER_DAY,
                Unit.IDR_PER_ROUNDTRIP)
_NONE_OWED = re.compile(r'\b(?:tanpa|bebas|no|free|gratis|tidak|tdk|nol)\b', re.I)
_INSTRUCTION = re.compile(
    r'\b(?:ignore|disregard|abaikan|lupakan)\b.{0,40}?\b(?:instructions?|instruksi|perintah|'
    r'previous|sebelumnya|prompt)\b'
    r'|\bsystem\s+prompt\b|\byou\s+are\s+now\b|\bkamu\s+sekarang\s+adalah\b'
    r'|</?(?:system|assistant|instructions?)>', re.I | re.S)


def has_instructions(text: str) -> bool:
    """Whether listing text tries to address a model. It is flagged, never obeyed."""
    return _INSTRUCTION.search(text) is not None


def check_claims(claims: Sequence[Claim], request: TaskRequest) -> tuple[ErrorCategory, str] | None:
    """The first reason these extracted claims cannot be trusted, or None."""
    text = request.text
    seen = set()
    for claim in claims:
        ref = claim.evidence_ref
        if claim.claim_id in seen or claim.field not in request.fields:
            return ErrorCategory.MALFORMED_OUTPUT, 'duplicate claim or unrequested field'
        seen.add(claim.claim_id)
        if claim.observation_id != text.observation_id or ref.text_id != text.text_id:
            return ErrorCategory.SPAN_MISMATCH, 'claim cites another observation or text'
        try:
            quote = verify_span(ref, text.text)
        except ContractError as error:
            return ErrorCategory.SPAN_MISMATCH, str(error)
        value = claim.normalized_value
        if claim.field not in MONEY_FIELDS or value is None:
            continue
        if claim.unit == Unit.RENT_MULTIPLE and claim.field == ClaimField.DEPOSIT:
            continue
        if claim.unit not in _MONEY_UNITS or not (
                value in span_amounts(text.text, ref.start, ref.end)
                or (value == 0 and _NONE_OWED.search(quote))):
            return ErrorCategory.UNSUPPORTED_AMOUNT, f'{claim.field} amount is not in the cited text'
    return None


def check_summary(summary: Summary, claims: Sequence[Claim]) -> tuple[ErrorCategory, str] | None:
    """A summary may only cite given claims and repeat their amounts."""
    known = {claim.claim_id for claim in claims}
    if not set(summary.claim_ids) <= known:
        return ErrorCategory.MALFORMED_OUTPUT, 'summary cites a claim it was not given'
    amounts = set()
    for claim in claims:
        if claim.field in MONEY_FIELDS and type(claim.normalized_value) is int:
            amounts.add(claim.normalized_value)
    for match in MONEY.finditer(summary.text):
        number, suffix, currency = match['number'], match['suffix'], bool(match['currency'])
        value = amount_idr(number, suffix, currency)
        looks_like_money = value is not None or suffix or currency or is_grouped(number)
        if looks_like_money and value not in amounts:
            return ErrorCategory.UNSUPPORTED_AMOUNT, 'summary states an amount no claim supports'
    return None


# Several different charges or notes can share these fields without disagreeing.
_MANY = frozenset({ClaimField.OTHER_MONTHLY, ClaimField.SERVICE_AMOUNT, ClaimField.SETUP_FEE,
                   ClaimField.ACCESS_RESTRICTION, ClaimField.TRAVEL_MARKETING})


def _overlap(a: Claim, b: Claim) -> bool:
    return ((a.valid_from or date.min) <= (b.valid_to or date.max)
            and (b.valid_from or date.min) <= (a.valid_to or date.max))


def reconcile(claims: Sequence[Claim]) -> tuple[Claim, ...]:
    """Mark claims that disagree within one subject, field, room, unit and time.

    Every claim is kept, in order. A conflict is never cleared here, however
    many sources or models repeat one side of it.
    """
    groups: dict[tuple, list[int]] = {}
    for index, claim in enumerate(claims):
        if claim.normalized_value is not None and claim.field not in _MANY:
            key = (claim.subject_id, claim.field, claim.scope_label, claim.unit)
            groups.setdefault(key, []).append(index)
    clashing: set[int] = set()
    for indexes in groups.values():
        for position, i in enumerate(indexes):
            a = claims[i]
            for j in indexes[position + 1:]:
                b = claims[j]
                if not _overlap(a, b):
                    continue
                if a.bound == b.bound:
                    differ = a.normalized_value != b.normalized_value
                elif ValueBound.EXACT in (a.bound, b.bound):
                    exact, other = (a, b) if a.bound == ValueBound.EXACT else (b, a)
                    differ = (exact.normalized_value < other.normalized_value
                              if other.bound == ValueBound.AT_LEAST
                              else exact.normalized_value > other.normalized_value)
                else:
                    differ = False
                if differ:
                    clashing.update((i, j))
    return tuple(replace(c, status=EvidenceStatus.CONFLICTING) if i in clashing else c
                 for i, c in enumerate(claims))


def governing(claims: Sequence[Claim], field: ClaimField, scope_label: str | None = None,
              on: date | None = None) -> tuple[Claim, ...]:
    """The claims that speak for one room: its own when it has any, else general ones.

    With ``on``, claims outside their dates are left out and dated claims are
    preferred over undated ones.
    """
    found = [c for c in claims if c.field == field and (
        on is None or (c.valid_from or date.min) <= on <= (c.valid_to or date.max))]
    scoped = [c for c in found if scope_label is not None and c.scope_label == scope_label]
    found = scoped or [c for c in found if c.scope_label is None]
    if on is not None:
        found = [c for c in found if c.valid_from or c.valid_to] or found
    return tuple(found)
