"""Dry-run planning and commit for JSONL, CSV and manual imports."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from typing import Any

from ...contracts import (
    AcquisitionMode, ClaimMethod, ContractError, DataKind, EvidenceStatus, FieldError, Observation,
    OfferBundle, Sighting, SourcePolicy, Store, file_digest, parse_json,
)
from ...evidence.reconcile import governing, reconcile
from ..policy import check_acquisition, check_fields, check_retention, default_policies
from ..redact import redact
from .build import _build
from .model import COLUMNS, MAX_BYTES, MAX_ROWS, Duplicate, ImportPlan, _RENT_FIELDS, _Row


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
