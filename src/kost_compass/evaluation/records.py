"""Input files of an evaluation. JSON and JSONL, validated like every contract record."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ..contracts import (
    CLASSIFICATION_LABELS, ClaimField, ClassificationField, ContractError, Count, DataKind, Digest,
    EvidenceResult, EvidenceStatus, FieldError, Idr, OfficeDays, Positive, Probability, Record,
    Relationship, Task, TaskRequest, Unit, ValueBound,
)


def problem(path: str, code: str, message: str) -> ContractError:
    return ContractError([FieldError(path, code, message)])


class Role(StrEnum):
    OFFERS = 'offers'
    SCENARIO = 'scenario'
    SPLITS = 'splits'
    CASES = 'cases'
    GOLD = 'gold'
    REPLAY = 'replay'
    VERIFIED = 'verified'
    PAIRS = 'pairs'
    SUMMARY_CHECKS = 'summary_checks'


class Split(StrEnum):
    PILOT = 'pilot'
    DEVELOPMENT = 'development'
    TEST = 'test'
    CHALLENGE = 'challenge'


class Origin(StrEnum):
    """Who produced an expected value or judgment. Invented values are never human labels."""

    INVENTED = 'invented'
    HUMAN = 'human'


class AnnotatorRole(StrEnum):
    PRIMARY = 'primary'
    SECOND = 'second'
    ADJUDICATED = 'adjudicated'


class ProviderRuns(StrEnum):
    INVENTED = 'invented'
    RECORDED = 'recorded'


class VerificationBasis(StrEnum):
    INVENTED_ORACLE = 'invented_oracle'
    BILL = 'bill'
    SIGNED_TERMS = 'signed_terms'
    TRIP_LOG = 'trip_log'
    SITE_VISIT = 'site_visit'


# --- Manifest -------------------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class InputRef(Record):
    role: Role
    path: str
    sha256: Digest


@dataclass(frozen=True, slots=True, kw_only=True)
class SystemSpec(Record):
    """A system and the tasks it must have a stored result for."""

    system_id: str
    tasks: tuple[Task, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Protocol(Record):
    """Definitions fixed before the held-out results are read."""

    protocol_version: str = '1.0'
    frozen_at: datetime | None = None
    code_sha: str | None = None
    main_endpoint: str = 'rent_and_period_exact'
    evaluate_split: Split = Split.TEST
    top_k: Positive = 3
    confident_from: Probability = 0.8
    attendance_days: tuple[OfficeDays, ...] = tuple(range(0, 23, 2))
    deviations: tuple[str, ...] = ()

    def _check(self) -> Iterator[FieldError]:
        if self.main_endpoint != 'rent_and_period_exact':
            yield FieldError('main_endpoint', 'unknown_value', 'must be rent_and_period_exact')
        if self.evaluate_split not in (Split.TEST, Split.CHALLENGE):
            yield FieldError('evaluate_split', 'invalid_value', 'accuracy is reported on test or challenge only')
        if not self.attendance_days:
            yield FieldError('attendance_days', 'empty', 'must contain at least one item')


@dataclass(frozen=True, slots=True, kw_only=True)
class Manifest(Record):
    manifest_version: str
    manifest_id: str
    data_kind: DataKind
    seed: int
    bootstrap_resamples: Positive
    inputs: tuple[InputRef, ...]
    protocol: Protocol = Protocol()
    systems: tuple[SystemSpec, ...] = ()
    provider_runs: ProviderRuns | None = None
    limitations: tuple[str, ...] = ()

    def _check(self) -> Iterator[FieldError]:
        if self.manifest_version != '1.0':
            yield FieldError('manifest_version', 'unsupported_version', 'must be 1.0')
        if not self.inputs:
            yield FieldError('inputs', 'empty', 'must contain at least one item')
        names = [s.system_id for s in self.systems]
        if len(set(names)) != len(names):
            yield FieldError('systems', 'duplicate_id', 'a system is listed twice')
        if (self.provider_runs is None) != (not self.systems):
            yield FieldError('provider_runs', 'status_mismatch', 'is required with systems and only then')
        if self.provider_runs == ProviderRuns.INVENTED and self.data_kind != DataKind.SYNTHETIC:
            yield FieldError('provider_runs', 'mixed_data_kinds', 'invented results cannot score real records')


# --- Splits ---------------------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class SplitItem(Record):
    """``item_id`` is an offer ID or the input ID of a case. ``group_id`` is its property group."""

    item_id: str
    group_id: str
    property_id: str | None
    split: Split
    source_id: str
    conditions: tuple[str, ...] = ()
    excluded_reason: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ItemLink(Record):
    """Items known to be related: a repost, an earlier version or a paraphrase."""

    left_item_id: str
    right_item_id: str
    reason: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SplitManifest(Record):
    split_version: str
    data_kind: DataKind
    frozen_at: datetime
    grouping_rule: str
    items: tuple[SplitItem, ...]
    links: tuple[ItemLink, ...] = ()


# --- Evidence evaluation --------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class EvaluationCase(Record):
    """One task on one input. Every system answers the same request."""

    data_kind: DataKind
    request: TaskRequest


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplayRow(Record):
    data_kind: DataKind
    system_id: str
    result: EvidenceResult


@dataclass(frozen=True, slots=True, kw_only=True)
class GoldValue(Record):
    """An expected value with the exact characters that state it."""

    field: ClaimField
    value: object
    unit: Unit
    start: Count
    end: Positive
    quote: str
    status: EvidenceStatus = EvidenceStatus.OBSERVED
    bound: ValueBound = ValueBound.EXACT
    scope_label: str | None = None
    rationale: str | None = None

    def _check(self) -> Iterator[FieldError]:
        if self.value is None or type(self.value) not in (int, str, bool):
            yield FieldError('value', 'invalid_type',
                             'must be an integer, string or boolean; leave out a field the source does not state')
        if self.status not in (EvidenceStatus.OBSERVED, EvidenceStatus.CONFLICTING):
            yield FieldError('status', 'invalid_value', 'must be observed or conflicting')


@dataclass(frozen=True, slots=True, kw_only=True)
class GoldLabel(Record):
    question: ClassificationField
    label: str
    rationale: str | None = None

    def _check(self) -> Iterator[FieldError]:
        labels = CLASSIFICATION_LABELS[self.question]
        if self.label not in labels:
            yield FieldError('label', 'unknown_value', 'must be one of: ' + ', '.join(labels))


@dataclass(frozen=True, slots=True, kw_only=True)
class GoldRecord(Record):
    """What the source text says. It is not a verified fact about the room.
    A requested field without a value here is one the text does not state."""

    data_kind: DataKind
    item_id: str
    annotator_id: str
    role: AnnotatorRole
    origin: Origin
    values: tuple[GoldValue, ...]
    labels: tuple[GoldLabel, ...]

    def _check(self) -> Iterator[FieldError]:
        yield from _origin(self.data_kind, self.origin)
        questions = [item.question for item in self.labels]
        if len(set(questions)) != len(questions):
            yield FieldError('labels', 'duplicate_id', 'a question is labeled twice')


def _origin(kind: DataKind, origin: Origin) -> Iterator[FieldError]:
    if (kind == DataKind.SYNTHETIC) != (origin == Origin.INVENTED):
        yield FieldError('origin', 'mixed_data_kinds', 'synthetic records are invented; real records need a human')


@dataclass(frozen=True, slots=True, kw_only=True)
class SummaryCheck(Record):
    """One reviewer's blinded count for one summary."""

    data_kind: DataKind
    item_id: str
    system_id: str
    reviewer_id: str
    origin: Origin
    blinded: bool
    claims_total: Count
    claims_supported: Count
    required_total: Count
    required_recalled: Count
    unsupported_prices: Count
    omitted_conflicts: Count
    words: Count

    def _check(self) -> Iterator[FieldError]:
        yield from _origin(self.data_kind, self.origin)
        if not self.blinded:
            yield FieldError('blinded', 'invalid_value', 'a judgment that saw the system name is not used')
        for part, total in (('claims_supported', 'claims_total'), ('required_recalled', 'required_total')):
            if getattr(self, part) > getattr(self, total):
                yield FieldError(part, 'out_of_range', f'must not exceed {total}')


# --- Decision evaluation --------------------------------------------------

@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedOffer(Record):
    """Facts established outside the listing for one offer in one scenario. Null is not verified."""

    data_kind: DataKind
    scenario_id: str
    offer_id: str
    basis: VerificationBasis
    recurring_idr: Idr | None
    move_in_idr: Idr | None
    roundtrip_minutes: Count | None
    commitment_months: Positive | None
    must_haves_met: bool | None

    def _check(self) -> Iterator[FieldError]:
        if (self.data_kind == DataKind.SYNTHETIC) != (self.basis == VerificationBasis.INVENTED_ORACLE):
            yield FieldError('basis', 'mixed_data_kinds', 'invented_oracle is for synthetic records and only them')


@dataclass(frozen=True, slots=True, kw_only=True)
class PairRow(Record):
    """One labeled pair and one matcher's answer. ``candidate`` says blocking proposed the pair;
    ``outside_blocks_sample`` marks a random pair drawn from outside the blocks."""

    data_kind: DataKind
    system_id: str
    left_item_id: str
    right_item_id: str
    origin: Origin
    gold: Relationship
    candidate: bool
    outside_blocks_sample: bool
    predicted: Relationship | None

    def _check(self) -> Iterator[FieldError]:
        yield from _origin(self.data_kind, self.origin)
        if self.left_item_id >= self.right_item_id:
            yield FieldError('right_item_id', 'invalid_pair', 'must sort after left_item_id')
        if self.candidate == (self.predicted is None):
            yield FieldError('predicted', 'status_mismatch', 'is required for a candidate pair and only then')
        if self.candidate and self.outside_blocks_sample:
            yield FieldError('outside_blocks_sample', 'status_mismatch', 'a candidate is inside a block')
