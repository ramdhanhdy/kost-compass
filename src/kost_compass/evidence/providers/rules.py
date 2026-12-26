"""Local rules provider: wraps the deterministic Indonesian reader."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from kost_compass.contracts import (CLASSIFICATION_LABELS, Claim, Classification,
                                    ClassificationField, ClaimField, Delivery, EvidenceKind,
                                    EvidenceRef, EvidenceStatus, ProviderInfo, Summary, Task,
                                    TaskRequest, canonical_json, file_digest, format_idr,
                                    text_digest)

from .. import idr, rules, spans
from ..rules import extract
from ..spans import CONFLICTING, Finding
from . import normalize
from .base import LOCAL_USAGE, Answer, BaseProvider
from .normalize import rule_claims


@lru_cache(maxsize=None)
def _code_digest() -> str:
    """Changing how text is read must invalidate stored rule results."""
    paths = [module.__file__ for module in (rules, spans, idr, normalize)] + [__file__]
    return text_digest(''.join(file_digest(Path(path).read_bytes()) for path in paths))


class RulesProvider(BaseProvider):
    delivery = Delivery.LOCAL

    def info(self, task: Task) -> ProviderInfo:
        return ProviderInfo(
            provider='rules', model=None, model_version=None, endpoint=None,
            prompt_version='rules-1', prompt_digest=_code_digest(),
            schema_digest=text_digest(canonical_json(
                {key: list(labels) for key, labels in CLASSIFICATION_LABELS.items()})),
            settings={})

    def _answer(self, request: TaskRequest) -> Answer:
        if request.task == Task.EXTRACT:
            return Answer(claims=rule_claims(request), usage=LOCAL_USAGE)
        if request.task == Task.CLASSIFY:
            return Answer(classifications=_classify(request), usage=LOCAL_USAGE)
        return Answer(summary=template_summary(request.claims), usage=LOCAL_USAGE)


# --- classify ----------------------------------------------------------------

_BATHROOM = {'inside': 'private', 'outside': 'shared', 'shared': 'shared'}
_PRICE_KINDS = {'rent': 'ordinary', 'regular': 'ordinary', 'promo': 'promo'}


def _label(question: ClassificationField, findings: list[Finding]) -> tuple[str, Finding | None]:
    if question == ClassificationField.STATEMENT_CONFLICT:
        clash = next((f for f in findings if f.status == CONFLICTING), None)
        if clash:
            return 'conflicting', clash
        return ('consistent', None) if findings else ('unknown', None)
    name = {'availability': 'vacancy', 'price_kind': 'price'}.get(question, str(question))
    relevant = [f for f in findings if f.field == name]
    for item in relevant:
        if item.status == CONFLICTING:
            return 'conflicting', item
    if question == ClassificationField.PRICE_KIND:
        stated = {_PRICE_KINDS[f.kind]: f for f in relevant if f.kind in _PRICE_KINDS}
        if len(stated) == 2:
            return 'both', stated['ordinary']
        return next(iter(stated.items()), ('unknown', None))
    values = {(_BATHROOM[f.value] if name == 'bathroom' else f.value): f
              for f in relevant if f.value is not None}
    # Different rooms or times can differ; one label cannot speak for the text then.
    return next(iter(values.items())) if len(values) == 1 else ('unknown', None)


def _classify(request: TaskRequest) -> tuple[Classification, ...]:
    text = request.text
    findings = extract(text.text)
    results = []
    for question in request.questions:
        label, item = _label(question, findings)
        ref = None if item is None else EvidenceRef(
            kind=EvidenceKind.TEXT_SPAN, sha256=text.sha256, text_id=text.text_id,
            start=item.start, end=item.end, quote=item.quote)
        results.append(Classification(
            field=question, label=label, confidence=None, probabilities=None,
            review_required=label in ('unknown', 'conflicting'), evidence_ref=ref))
    return tuple(results)


# --- summarize ---------------------------------------------------------------

_BILLING = {'included': 'termasuk sewa', 'separate': 'dibayar terpisah', 'capped': 'termasuk sampai batas'}
_UNITS = {'idr_per_month': ' per bulan', 'idr_per_year': ' per tahun', 'idr_per_day': ' per hari'}


def template_summary(claims: tuple[Claim, ...]) -> Summary:
    """At most three Indonesian sentences that only restate the given claims."""
    stated, unsure, known = [], [], set()
    for claim in claims:
        value = claim.normalized_value
        scope = f' ({claim.scope_label})' if claim.scope_label else ''
        field = claim.field
        if claim.status == EvidenceStatus.CONFLICTING:
            continue
        if value is None:
            continue
        if field in (ClaimField.RENT_ORDINARY, ClaimField.RENT_PROMO) and type(value) is int:
            name = 'harga promo' if field == ClaimField.RENT_PROMO else 'harga normal'
            if claim.bound == 'at_least':
                name += ' mulai dari'
            stated.append(f'{name}{scope} {format_idr(value)}{_UNITS.get(claim.unit, "")}')
            if field == ClaimField.RENT_ORDINARY and claim.bound == 'exact':
                known.add('harga sewa')
        elif field == ClaimField.DEPOSIT:
            amount = f'{value}x sewa' if claim.unit == 'rent_multiple' else format_idr(value)
            stated.append(f'uang jaminan{scope} {amount}')
            known.add('uang jaminan')
        elif field == ClaimField.ELECTRICITY_BILLING and value in _BILLING:
            stated.append(f'listrik{scope} {_BILLING[value]}')
            if value == 'included':
                known.add('biaya listrik')
        elif field == ClaimField.ELECTRICITY_AMOUNT:
            stated.append(f'biaya listrik{scope} {format_idr(value)}{_UNITS.get(claim.unit, "")}')
            known.add('biaya listrik')

    conflicts = sorted({_NAMES.get(c.field, 'keterangan lain') for c in claims
                        if c.status == EvidenceStatus.CONFLICTING})
    unsure = [name for name in ('harga sewa', 'uang jaminan', 'biaya listrik')
              if name not in known and name not in conflicts]
    sentences = []
    if stated:
        text = '; '.join(dict.fromkeys(stated))
        sentences.append(text[0].upper() + text[1:] + '.')
    if unsure or conflicts:
        parts = []
        if unsure:
            parts.append('Belum pasti: ' + ', '.join(unsure))
        if conflicts:
            parts.append(('bertentangan: ' if parts else 'Bertentangan: ') + ', '.join(conflicts))
        sentences.append('; '.join(parts) + '.')
        sentences.append(f'Tanyakan ke pemilik: berapa {(conflicts or unsure)[0]} yang berlaku?')
    if not sentences:
        sentences.append('Tidak ada biaya yang dapat diringkas.')
    return Summary(text=' '.join(sentences), claim_ids=tuple(c.claim_id for c in claims),
                   from_template=True)


_NAMES = {
    ClaimField.RENT_ORDINARY: 'harga sewa', ClaimField.RENT_PROMO: 'harga promo',
    ClaimField.DEPOSIT: 'uang jaminan', ClaimField.ELECTRICITY_BILLING: 'biaya listrik',
    ClaimField.ELECTRICITY_AMOUNT: 'biaya listrik', ClaimField.WATER_BILLING: 'biaya air',
    ClaimField.AVAILABILITY: 'ketersediaan kamar', ClaimField.FACILITY: 'fasilitas',
}
