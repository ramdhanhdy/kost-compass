"""Score stored evidence results against expected values. No provider is ever called."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

from ..contracts import (
    ClaimField, ContractError, Delivery, EvidenceKind, EvidenceResult, EvidenceStatus, FieldError,
    ReplayMissError, Task, WorkState, replay_key, verify_span,
)
from .metrics import (
    NO_ANSWER, Bootstrap, Confusion, class_scores, macro_f1, mcnemar_exact, measured, paired_difference,
    percentile, share, tally, unavailable,
)
from .records import (
    AnnotatorRole, EvaluationCase, GoldRecord, PairRow, Protocol, ProviderRuns, ReplayRow, Split,
    SummaryCheck, SystemSpec, problem,
)
from .splits import SplitIndex
from .tables import Table

SCORED_SPLITS = (Split.DEVELOPMENT, Split.TEST, Split.CHALLENGE)
Metrics = list  # of contracts.Metric


@dataclass(frozen=True, slots=True)
class Answers:
    """Every scored case with its stored result per system."""

    cases: tuple[EvaluationCase, ...]
    systems: tuple[SystemSpec, ...]
    results: dict[tuple[str, Task, str], EvidenceResult]
    gold: dict[str, GoldRecord]

    def of(self, system_id: str, task: Task, index: SplitIndex,
           split: Split) -> Iterator[tuple[EvaluationCase, GoldRecord, EvidenceResult]]:
        """Annotated cases of one split that this system had to answer."""
        for case in self.cases:
            item = case.request.input_id
            if case.request.task == task and index.usable(item, split) and item in self.gold:
                yield case, self.gold[item], self.results[system_id, task, item]


def choose_gold(records: Sequence[GoldRecord]) -> dict[str, GoldRecord]:
    """The adjudicated record when there is one, otherwise the primary."""
    chosen: dict[str, GoldRecord] = {}
    seen: set[tuple[str, str]] = set()
    for record in records:
        if (record.item_id, record.role) in seen:
            raise problem('gold', 'duplicate_id', f'{record.item_id} has two {record.role} records')
        seen.add((record.item_id, record.role))
        if record.role == AnnotatorRole.ADJUDICATED or (
                record.role == AnnotatorRole.PRIMARY and record.item_id not in chosen):
            chosen[record.item_id] = record
    return chosen


def match_replay(cases: Sequence[EvaluationCase], rows: Sequence[ReplayRow], systems: Sequence[SystemSpec],
                 gold: Sequence[GoldRecord], index: SplitIndex) -> Answers:
    """Tie each case to the stored result for exactly that input and configuration."""
    texts = {}
    seen: set[tuple[Task, str]] = set()
    for case in cases:
        request = case.request
        if (request.task, request.input_id) in seen:
            raise problem('cases', 'duplicate_id', f'{request.input_id} has two {request.task} cases')
        seen.add((request.task, request.input_id))
        if request.text is not None:
            texts[request.input_id] = request.text.text

    errors: list[FieldError] = []
    for record in gold:
        if record.item_id not in index.items:
            errors.append(FieldError('gold', 'unassigned_item', f'{record.item_id} has no split'))
        for value in record.values:
            text = texts.get(record.item_id)
            if text is not None and text[value.start:value.end] != value.quote:
                errors.append(FieldError('gold', 'span_mismatch',
                                         f'{record.item_id} {value.field}: quote is not at its span'))

    known = {spec.system_id for spec in systems}
    stored: dict[tuple[str, Task, str], EvidenceResult] = {}
    for row in rows:
        key = row.system_id, row.result.task, row.result.input_id
        if row.system_id not in known:
            errors.append(FieldError('replay', 'unknown_reference', f'{row.system_id} is not in systems'))
        if key in stored:
            errors.append(FieldError('replay', 'duplicate_id', f'two results for {" ".join(key)}'))
        stored[key] = row.result
    if errors:
        raise ContractError(errors)

    results = {}
    for spec in systems:
        for task in spec.tasks:
            configurations = set()
            for case in cases:
                request = case.request
                item = index.items[request.input_id]
                if request.task != task or item.split not in SCORED_SPLITS or item.excluded_reason is not None:
                    continue
                key = spec.system_id, task, request.input_id
                result = stored.get(key)
                if result is None:
                    raise ReplayMissError(f'No stored {task} result of {spec.system_id} for {request.input_id}')
                if result.replay_key != replay_key(request, result.provider):
                    raise ReplayMissError(f'The stored {task} result of {spec.system_id} for {request.input_id} '
                                          'belongs to another input or configuration')
                configurations.add(result.provider.to_json())
                _verify_spans(result, texts.get(request.input_id))
                results[key] = result
            if len(configurations) > 1:
                raise problem('replay', 'mixed_configurations',
                              f'{spec.system_id} used {len(configurations)} configurations for {task}')
    return Answers(tuple(cases), tuple(systems), results, choose_gold(gold))


def _verify_spans(result: EvidenceResult, text: str | None) -> None:
    refs = [claim.evidence_ref for claim in result.claims]
    refs += [item.evidence_ref for item in result.classifications if item.evidence_ref]
    for ref in refs:
        if ref.kind == EvidenceKind.TEXT_SPAN and text is not None:
            try:
                verify_span(ref, text)
            except ContractError as error:
                raise ContractError(error.under(f'replay.{result.input_id}.evidence_ref')) from None


# --- Extraction -----------------------------------------------------------

def _fact(value: object, unit: str, bound: str, scope: str | None, conflicting: bool) -> tuple:
    # The type is part of the fact because True == 1 in Python.
    return type(value).__name__, value, str(unit), str(bound), (scope or '').casefold(), conflicting


def expected_facts(gold: GoldRecord, name: ClaimField) -> frozenset:
    return frozenset(_fact(v.value, v.unit, v.bound, v.scope_label, v.status == EvidenceStatus.CONFLICTING)
                     for v in gold.values if v.field == name)


def claimed_facts(result: EvidenceResult, name: ClaimField) -> frozenset:
    return frozenset(_fact(c.normalized_value, c.unit, c.bound, c.scope_label,
                           c.status == EvidenceStatus.CONFLICTING)
                     for c in result.claims if c.field == name and c.normalized_value is not None)


def slot_outcome(expected: frozenset, claimed: frozenset, answered: bool) -> str:
    """What happened to one field of one input."""
    if not answered:
        return NO_ANSWER
    if expected == claimed:
        return 'exact' if expected else 'correctly_missing'
    if not expected:
        return 'false_assertion'
    return 'wrong_value' if claimed else 'omission'


def _gold_spans(gold: GoldRecord, fields: Sequence[ClaimField]) -> set[tuple[str, int, int]]:
    return {(v.field.value, v.start, v.end) for v in gold.values if v.field in fields}


def _claim_spans(result: EvidenceResult) -> set[tuple[str, int, int]]:
    return {(c.field.value, c.evidence_ref.start, c.evidence_ref.end) for c in result.claims
            if c.normalized_value is not None and c.evidence_ref.kind == EvidenceKind.TEXT_SPAN}


def _characters(spans: set[tuple[str, int, int]]) -> set[tuple[str, int]]:
    return {(name, at) for name, start, end in spans for at in range(start, end)}


def _f1(parts: Sequence[tuple[int, int, int]]) -> Fraction | None:
    """(matches, claimed, expected) per group to micro F1."""
    both = sum(p[1] + p[2] for p in parts)
    return Fraction(2 * sum(p[0] for p in parts), both) if both else None


@dataclass(slots=True)
class _Scores:
    """Per-system records kept for paired comparisons."""

    endpoint: dict[str, dict[tuple[str, ...], bool]] = field(default_factory=dict)
    labels: dict[str, dict[tuple[str, ...], bool]] = field(default_factory=dict)


OUTCOMES = ('exact', 'correctly_missing', 'wrong_value', 'omission', 'false_assertion', NO_ANSWER)


def score_extraction(answers: Answers, index: SplitIndex, protocol: Protocol, bootstrap: Bootstrap,
                     metrics: Metrics, scores: _Scores) -> list[Table]:
    slots = Table('extraction_fields', ('split', 'system', 'field', 'slots', *OUTCOMES))
    failures = Table('failure_cases', ('system', 'task', 'item', 'field', 'expected', 'answer', 'outcome'))
    rent = ClaimField.RENT_ORDINARY
    for spec in answers.systems:
        if Task.EXTRACT not in spec.tasks:
            continue
        system = spec.system_id
        for split in dict.fromkeys((protocol.evaluate_split, Split.CHALLENGE)):
            counts: dict[str, Counter[str]] = {}
            endpoint, present, asserted, missed = [], [], [], []
            spans: dict[str, list[int]] = {}
            characters: dict[str, list[int]] = {}
            shown = 0
            for case, gold, result in answers.of(system, Task.EXTRACT, index, split):
                item = case.request.input_id
                group = index.group(item)
                answered = result.status == WorkState.SUCCEEDED
                for name in case.request.fields:
                    expected, claimed = expected_facts(gold, name), claimed_facts(result, name)
                    outcome = slot_outcome(expected, claimed, answered)
                    counts.setdefault(name.value, Counter())[outcome] += 1
                    if name == rent:
                        right = outcome in ('exact', 'correctly_missing')
                        endpoint.append((item, group, right))
                        if expected:
                            present.append((group, outcome == 'exact'))
                    if expected:
                        missed.append((group, outcome in ('omission', NO_ANSWER)))
                    else:
                        asserted.append((group, outcome == 'false_assertion'))
                    if (split == protocol.evaluate_split and shown < 5
                            and outcome not in ('exact', 'correctly_missing')):
                        shown += 1
                        failures.add(system, 'extract', item, name.value, _show(expected), _show(claimed), outcome)
                truth, said = _gold_spans(gold, case.request.fields), _claim_spans(result)
                for store, left, right in ((spans, truth, said),
                                           (characters, _characters(truth), _characters(said))):
                    row = store.setdefault(group, [0, 0, 0])
                    for i, number in enumerate((len(left & right), len(right), len(left))):
                        row[i] += number
            for name in sorted(counts):
                row = counts[name]
                slots.add(split.value, system, name, row.total(), *(row[outcome] for outcome in OUTCOMES))
            if split != protocol.evaluate_split:
                continue
            none = 'No annotated extraction case in this split'
            scores.endpoint[system] = {(item,): right for item, _, right in endpoint}
            metrics.append(share(f'main_endpoint.{system}', tally((g, r) for _, g, r in endpoint), bootstrap, none))
            metrics.append(share(f'rent_when_present.{system}', tally(present), bootstrap,
                                 'No annotated case states an ordinary rent'))
            metrics.append(share(f'false_assertion.{system}', tally(asserted), bootstrap,
                                 'Every requested field is stated in every case'))
            metrics.append(share(f'missed_value.{system}', tally(missed), bootstrap,
                                 'No requested field is stated in any case'))
            for label, store in (('exact_span_f1', spans), ('character_span_f1', characters)):
                name = f'{label}.{system}'
                parts = [tuple(store[key]) for key in sorted(store)]
                value = _f1(parts)
                if value is None:
                    metrics.append(unavailable(name, 'No expected or claimed span', 'f1'))
                else:
                    metrics.append(measured(
                        name, value, 'f1', numerator=2 * sum(p[0] for p in parts),
                        denominator=sum(p[1] + p[2] for p in parts), groups=len(parts),
                        interval=bootstrap.interval(name, parts, _f1)))
    return [slots, failures]


def _show(facts: frozenset) -> str:
    shown = sorted(' '.join(str(part) for part in (value, unit, '' if bound == 'exact' else bound, scope,
                                                   'conflicting' if conflicting else '') if part != '')
                   for _, value, unit, bound, scope, conflicting in facts)
    return ' | '.join(shown) or 'not stated'


# --- Classification -------------------------------------------------------

@dataclass(frozen=True, slots=True)
class _Label:
    item: str
    group: str
    question: str
    gold: str
    answer: str
    confidence: float | None
    probabilities: dict[str, float] | None


def _labels(answers: Answers, system: str, index: SplitIndex, split: Split) -> list[_Label]:
    rows = []
    for case, gold, result in answers.of(system, Task.CLASSIFY, index, split):
        item = case.request.input_id
        expected = {label.question: label.label for label in gold.labels}
        given = {label.field: label for label in result.classifications}
        for question in case.request.questions:
            if question in expected:
                answer = given.get(question)
                rows.append(_Label(item, index.group(item), question.value, expected[question],
                                   answer.label if answer else NO_ANSWER, answer.confidence if answer else None,
                                   answer.probabilities if answer else None))
    return rows


def score_classification(answers: Answers, index: SplitIndex, protocol: Protocol, bootstrap: Bootstrap,
                         metrics: Metrics, scores: _Scores) -> list[Table]:
    confusion = Table('confusion', ('split', 'system', 'question', 'expected', 'answer', 'count'))
    classes = Table('class_scores', ('system', 'question', 'label', 'expected_count', 'true_positive',
                                     'false_positive', 'false_negative'))
    curve = Table('error_coverage', ('split', 'system', 'threshold', 'records', 'answered', 'coverage',
                                     'errors', 'error_share'))
    reliability = Table('reliability', ('split', 'system', 'confidence_from', 'confidence_to', 'records',
                                        'mean_confidence', 'correct'))
    for spec in answers.systems:
        if Task.CLASSIFY not in spec.tasks:
            continue
        system = spec.system_id
        for split in dict.fromkeys((protocol.evaluate_split, Split.CHALLENGE)):
            counts = Counter((r.question, r.gold, r.answer) for r in _labels(answers, system, index, split))
            for (question, gold, answer), count in sorted(counts.items()):
                confusion.add(split.value, system, question, gold, answer, count)

        rows = _labels(answers, system, index, protocol.evaluate_split)
        none = 'No annotated classification case in this split'
        for question in sorted({row.question for row in rows}):
            by_group: dict[str, Confusion] = {}
            for row in rows:
                if row.question == question:
                    by_group.setdefault(row.group, Confusion())[row.gold, row.answer] += 1
            parts = [by_group[group] for group in sorted(by_group)]
            name = f'macro_f1.{system}.{question}'
            metrics.append(measured(name, macro_f1(parts), 'f1', groups=len(parts),
                                    denominator=sum(part.total() for part in parts),
                                    interval=bootstrap.interval(name, parts, macro_f1)))
            total = sum(parts, Confusion())
            for label in sorted({label for pair in total for label in pair} - {NO_ANSWER}):
                hit, wrong, missed = class_scores(total, label)
                classes.add(system, question, label, hit + missed, hit, wrong, missed)
        if not rows:
            metrics.append(unavailable(f'macro_f1.{system}', none, 'f1', denominator=0))

        scores.labels[system] = {(row.item, row.question): row.gold == row.answer for row in rows}
        metrics.append(share(f'label_accuracy.{system}', tally((r.group, r.gold == r.answer) for r in rows),
                             bootstrap, none))
        metrics.append(share(f'unknown_recall.{system}',
                             tally((r.group, r.answer == 'unknown') for r in rows if r.gold == 'unknown'),
                             bootstrap, 'No expected answer is unknown'))
        sure = [r for r in rows if r.confidence is not None and r.answer != 'unknown'
                and r.confidence >= protocol.confident_from]
        metrics.append(share(f'confident_wrong.{system}', tally((r.group, r.gold != r.answer) for r in sure),
                             bootstrap, f'No answer reports a confidence of {protocol.confident_from} or more'))
        scored = [r for r in rows if r.probabilities is not None]
        if scored:
            metrics.append(measured(f'brier.{system}', sum(map(_brier, scored), Fraction(0)) / len(scored),
                                    'brier_score', denominator=len(scored),
                                    groups=len({r.group for r in scored})))
        else:
            metrics.append(unavailable(f'brier.{system}', 'No answer reports label probabilities', 'brier_score',
                                       denominator=0))
        _reliability(reliability, protocol.evaluate_split, system, rows)
        _curve(curve, system, _labels(answers, system, index, Split.DEVELOPMENT))
    return [confusion, classes, curve, reliability]


def _brier(row: _Label) -> Fraction:
    chances = row.probabilities or {}
    return sum(((Fraction(chances.get(label, 0)) - (label == row.gold)) ** 2
                for label in {*chances, row.gold}), Fraction(0))


def _reliability(table: Table, split: Split, system: str, rows: Sequence[_Label]) -> None:
    bins: dict[int, list[_Label]] = {}
    for row in rows:
        if row.confidence is not None:
            bins.setdefault(min(4, int(row.confidence * 5)), []).append(row)
    for number, members in sorted(bins.items()):
        mean = sum(Fraction(row.confidence) for row in members) / len(members)
        table.add(split.value, system, Decimal(number) / 5, Decimal(number + 1) / 5, len(members), mean,
                  sum(row.gold == row.answer for row in members))


def _curve(table: Table, system: str, rows: Sequence[_Label]) -> None:
    """Error among answered against coverage as the review threshold rises. Development data only."""
    given = [row for row in rows if row.answer not in ('unknown', NO_ANSWER)]
    thresholds: list[float | None] = [None]
    if given and all(row.confidence is not None for row in given):
        thresholds += sorted({row.confidence for row in given})
    for threshold in thresholds if rows else ():
        kept = [row for row in given if threshold is None or row.confidence >= threshold]
        errors = sum(row.gold != row.answer for row in kept)
        table.add(Split.DEVELOPMENT.value, system, 'none' if threshold is None else threshold, len(rows),
                  len(kept), Fraction(len(kept), len(rows)), errors,
                  Fraction(errors, len(kept)) if kept else None)


# --- Paired systems, agreement, summaries, pairs, operations ---------------

def compare_systems(answers: Answers, index: SplitIndex, bootstrap: Bootstrap, metrics: Metrics,
                    scores: _Scores) -> Table:
    """Differences on the inputs both systems had to answer."""
    table = Table('paired_differences', (
        'measure', 'left', 'right', 'records', 'groups', 'left_correct', 'right_correct', 'only_left',
        'only_right', 'difference', 'ci_low', 'ci_high', 'mcnemar_p', 'mcnemar_note'))
    names = [spec.system_id for spec in answers.systems]
    for measure, store in (('main_endpoint', scores.endpoint), ('label_accuracy', scores.labels)):
        for i, left in enumerate(names):
            for right in names[i + 1:]:
                common = sorted(store.get(left, {}).keys() & store.get(right, {}).keys())
                if not common:
                    continue
                by_group: dict[str, list[int]] = {}
                only_left = only_right = 0
                for key in common:
                    a, b = store[left][key], store[right][key]
                    only_left += a and not b
                    only_right += b and not a
                    row = by_group.setdefault(index.group(key[0]), [0, 0, 0])
                    row[0] += a
                    row[1] += b
                    row[2] += 1
                parts = [tuple(by_group[group]) for group in sorted(by_group)]
                name = f'{measure}_difference.{left}.{right}'
                interval = bootstrap.interval(name, parts, paired_difference)
                metric = measured(name, paired_difference(parts), 'share_difference',
                                  numerator=only_left - only_right, denominator=len(common), groups=len(parts),
                                  interval=interval)
                metrics.append(metric)
                independent = all(part[2] == 1 for part in parts)
                p_value = mcnemar_exact(only_left, only_right) if independent else None
                note = ('exact, independent pairs' if p_value is not None else
                        'no discordant pair' if independent else 'pairs share a property group')
                table.add(measure, left, right, len(common), len(parts), sum(p[0] for p in parts),
                          sum(p[1] for p in parts), only_left, only_right, metric.value, metric.ci_low,
                          metric.ci_high, p_value, note)
    return table


def score_agreement(gold: Sequence[GoldRecord], index: SplitIndex, bootstrap: Bootstrap,
                    metrics: Metrics) -> None:
    """Raw agreement of two independent annotators, before adjudication."""
    by_role = {(record.item_id, record.role): record for record in gold}
    rent, labels = [], []
    for (item, role), second in by_role.items():
        first = by_role.get((item, AnnotatorRole.PRIMARY))
        if role != AnnotatorRole.SECOND or first is None:
            continue
        if first.annotator_id == second.annotator_id:
            raise problem('gold', 'invalid_value', f'{item}: the second annotator is the first one')
        group = index.group(item)
        rent.append((group, expected_facts(first, ClaimField.RENT_ORDINARY)
                     == expected_facts(second, ClaimField.RENT_ORDINARY)))
        other = {label.question: label.label for label in second.labels}
        labels += [(group, other[label.question] == label.label) for label in first.labels
                   if label.question in other]
    reason = 'No record has a second annotator'
    metrics.append(share('annotator_agreement.rent', tally(rent), bootstrap, reason))
    metrics.append(share('annotator_agreement.labels', tally(labels), bootstrap, reason))


def score_summaries(checks: Sequence[SummaryCheck], index: SplitIndex, protocol: Protocol,
                    bootstrap: Bootstrap, metrics: Metrics) -> Table:
    table = Table('summary_checks', ('system', 'summaries', 'claims_supported', 'claims_total',
                                     'required_recalled', 'required_total', 'unsupported_prices',
                                     'omitted_conflicts', 'mean_words'))
    scored = [check for check in checks if index.usable(check.item_id, protocol.evaluate_split)]
    for system in sorted({check.system_id for check in scored}):
        rows = [check for check in scored if check.system_id == system]
        for name, part, whole in (('summary_support', 'claims_supported', 'claims_total'),
                                  ('summary_recall', 'required_recalled', 'required_total')):
            by_group: dict[str, tuple[int, int]] = {}
            for row in rows:
                group = index.group(row.item_id)
                top, bottom = by_group.get(group, (0, 0))
                by_group[group] = top + getattr(row, part), bottom + getattr(row, whole)
            metrics.append(share(f'{name}.{system}', by_group, bootstrap, 'No claim to check'))
        table.add(system, len(rows), *(sum(getattr(row, name) for row in rows) for name in table.columns[2:8]),
                  Fraction(sum(row.words for row in rows), len(rows)))
    if not scored:
        for name in ('summary_support', 'summary_recall'):
            metrics.append(unavailable(name, 'No blinded human check of a summary', denominator=0))
    return table


LEVELS = ('same_offer', 'same_room_type', 'same_property')


def score_pairs(rows: Sequence[PairRow], index: SplitIndex, protocol: Protocol, metrics: Metrics) -> Table:
    """Entity matching. A stronger relationship counts as every weaker one too.
    No interval: a pair can span two property groups, so pairs are not independent."""
    table = Table('entity_matching', ('system', 'level', 'pairs', 'expected_same', 'said_same', 'correct',
                                      'false_merges', 'candidate_recall_hits', 'random_outside_pairs',
                                      'random_outside_same'))
    seen = set()
    for row in rows:
        key = row.system_id, row.left_item_id, row.right_item_id
        if key in seen:
            raise problem('pairs', 'duplicate_id', f'two answers for {" ".join(key)}')
        seen.add(key)
        for item in key[1:]:
            if item not in index.items:
                raise problem('pairs', 'unassigned_item', f'{item} has no split')
        if index.items[row.left_item_id].split != index.items[row.right_item_id].split:
            raise problem('pairs', 'split_leakage', f'{" and ".join(key[1:])} are in different splits')
    used = [row for row in rows if index.usable(row.left_item_id, protocol.evaluate_split)
            and index.usable(row.right_item_id, protocol.evaluate_split)
            and row.gold != 'insufficient_evidence']
    for system in sorted({row.system_id for row in used}):
        mine = [row for row in used if row.system_id == system]
        for i, level in enumerate(LEVELS):
            same = LEVELS[:i + 1]
            expected = [row for row in mine if row.gold in same]
            said = [row for row in mine if row.predicted in same]
            correct = sum(row.gold in same for row in said)
            blocked = sum(row.candidate for row in expected)
            outside = [row for row in mine if row.outside_blocks_sample]
            table.add(system, level, len(mine), len(expected), len(said), correct, len(said) - correct, blocked,
                      len(outside), sum(row.gold in same for row in outside))
            for name, top, bottom, reason in (
                    ('pair_precision', correct, len(said), 'The matcher merged no pair'),
                    ('pair_recall', correct, len(expected), 'No labeled pair is the same'),
                    ('candidate_recall', blocked, len(expected), 'No labeled pair is the same')):
                metrics.append(_plain_share(f'{name}.{system}.{level}', top, bottom, reason))
        metrics.append(_plain_share(f'pair_unresolved.{system}',
                                    sum(row.predicted == 'insufficient_evidence' for row in mine), len(mine), ''))
    if not used:
        for name in ('pair_precision', 'pair_recall', 'candidate_recall', 'pair_unresolved'):
            metrics.append(unavailable(name, 'No labeled pair', denominator=0))
    return table


def _plain_share(name: str, top: int, bottom: int, reason: str):
    if not bottom:
        return unavailable(name, reason, numerator=0, denominator=0)
    return measured(name, Fraction(top, bottom), 'share', numerator=top, denominator=bottom)


def score_operations(answers: Answers, runs: ProviderRuns, metrics: Metrics) -> Table:
    """Failures, time and cost as stored. Invented results have no time or cost to report."""
    table = Table('operations', ('system', 'task', 'delivery', 'requests', 'valid', 'invalid', 'failed',
                                 'attempts', 'p50_ms', 'p95_ms', 'valid_per_minute', 'input_tokens',
                                 'output_tokens', 'cost', 'currency', 'requests_without_cost',
                                 'cost_per_1000_valid'))
    groups: dict[tuple[str, Task, Delivery], list[EvidenceResult]] = {}
    for (system, task, _), result in answers.results.items():
        groups.setdefault((system, task, result.delivery), []).append(result)
    recorded = runs == ProviderRuns.RECORDED
    for (system, task, delivery), results in sorted(groups.items()):
        valid = sum(r.status == WorkState.SUCCEEDED for r in results)
        invalid = sum(r.status == WorkState.INVALID for r in results)
        times = [r.elapsed_ms for r in results]
        costs = [r.usage.cost for r in results]
        currencies = {r.usage.currency for r in results if r.usage.cost is not None}
        unpriced = sum(cost is None or r.usage.billing_uncertain for cost, r in zip(costs, results))
        # A failed request that was charged is part of the cost of the valid ones.
        cost = sum(costs, Decimal(0)) if recorded and not unpriced and len(currencies) == 1 else None
        per_valid = Fraction(cost) * 1000 / valid if cost is not None and valid else None
        tokens = [None if not recorded or any(getattr(r.usage, name) is None for r in results)
                  else sum(getattr(r.usage, name) for r in results) for name in ('input_tokens', 'output_tokens')]
        table.add(system, task.value, delivery.value, len(results), valid, invalid, len(results) - valid - invalid,
                  sum(r.attempts for r in results), percentile(times, 50) if recorded else None,
                  percentile(times, 95) if recorded else None,
                  Fraction(valid * 60_000, sum(times)) if recorded and sum(times) else None, *tokens,
                  cost, min(currencies) if cost is not None else None, unpriced, per_valid)
        name = f'{system}.{task}.{delivery}'
        if not recorded:
            reason = 'The stored results are invented, so they carry no measured time or cost'
            metrics.append(unavailable(f'latency_p50.{name}', reason, 'ms'))
            metrics.append(unavailable(f'cost_per_1000_valid.{name}', reason, 'currency'))
            continue
        for percent in (50, 95):
            metrics.append(measured(f'latency_p{percent}.{name}', percentile(times, percent), 'ms',
                                    denominator=len(times), places=0))
        if per_valid is None:
            reason = (f'{unpriced} of {len(results)} requests have no certain cost' if unpriced else
                      'No valid output' if not valid else 'Costs are in several currencies')
            metrics.append(unavailable(f'cost_per_1000_valid.{name}', reason, 'currency', denominator=valid))
        else:
            metrics.append(measured(f'cost_per_1000_valid.{name}', per_valid, min(currencies), denominator=valid,
                                    places=6))
    return table


def score_evidence(answers: Answers, gold: Sequence[GoldRecord], index: SplitIndex, protocol: Protocol,
                   runs: ProviderRuns, bootstrap: Bootstrap, metrics: Metrics) -> list[Table]:
    scores = _Scores()
    tables = score_extraction(answers, index, protocol, bootstrap, metrics, scores)
    tables += score_classification(answers, index, protocol, bootstrap, metrics, scores)
    tables.append(compare_systems(answers, index, bootstrap, metrics, scores))
    tables.append(score_operations(answers, runs, metrics))
    score_agreement(gold, index, bootstrap, metrics)
    return tables
