"""Run one evaluation manifest from start to finish."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

from ..contracts import (
    CONTRACT_VERSION, ContractError, DataKind, EvaluationReport, FieldError, Metric, OfferBundle, Record,
    Scenario, file_digest, parse_offers,
)
from .charts import attendance_chart, coverage_chart, interval_chart
from .evidence import match_replay, score_evidence, score_pairs, score_summaries
from .metrics import FEW_GROUPS, Bootstrap, unavailable
from .ranking import score_decisions
from .records import (
    EvaluationCase, GoldRecord, InputRef, Manifest, PairRow, ProviderRuns, ReplayRow, Role, SplitManifest,
    SummaryCheck, VerifiedOffer, problem,
)
from .splits import SplitIndex, check_splits, normalized_text
from .tables import Table

R = TypeVar('R', bound=Record)


def _label(manifest: Manifest) -> str:
    if manifest.data_kind == DataKind.REAL:
        return 'Result on the real records named in the manifest'
    if manifest.provider_runs == ProviderRuns.RECORDED:
        return 'Recorded provider answers on invented texts'
    return 'Synthetic replay, not a measured result'


def _decode(data: bytes, path: str) -> str:
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise problem(path, 'invalid_text', 'is not UTF-8') from None


def _jsonl(record: type[R], text: str) -> list[R]:
    rows: list[R] = []
    errors: list[FieldError] = []
    for number, line in enumerate(text.split('\n'), 1):
        if line.strip():
            try:
                rows.append(record.from_json(line))
            except ContractError as error:
                errors += error.under(f'line[{number}]')
    if errors:
        raise ContractError(errors)
    return rows


class _Inputs:
    """Every input file, read once, digest checked, data kind checked."""

    def __init__(self, folder: Path, manifest: Manifest):
        self.offers: list[OfferBundle] = []
        self.scenarios: list[Scenario] = []
        self.splits: SplitManifest | None = None
        self.cases: list[EvaluationCase] = []
        self.gold: list[GoldRecord] = []
        self.replay: list[ReplayRow] = []
        self.verified: list[VerifiedOffer] = []
        self.pairs: list[PairRow] = []
        self.summary_checks: list[SummaryCheck] = []
        for i, item in enumerate(manifest.inputs):
            path = f'inputs[{i}]'
            if Path(item.path).is_absolute():
                raise problem(f'{path}.path', 'invalid_value', 'must be relative to the manifest')
            data = (folder / item.path).read_bytes()
            if file_digest(data) != item.sha256:
                raise problem(f'{path}.sha256', 'digest_mismatch', f'{item.path} has changed')
            try:
                records = self._load(item, _decode(data, item.path))
            except ContractError as error:
                raise ContractError(error.under(f'{path}({item.path})')) from None
            for record in records:
                if record.data_kind != manifest.data_kind:
                    raise problem(f'{path}.data_kind', 'mixed_data_kinds',
                                  f'{item.path} holds {record.data_kind} records in a {manifest.data_kind} run')

    def _load(self, item: InputRef, text: str) -> Sequence:
        if item.role == Role.OFFERS:
            offers = parse_offers(text)
            known = {bundle.offer_id for bundle in self.offers}
            for bundle in offers:
                if bundle.offer_id in known:
                    raise problem('offer.offer_id', 'duplicate_id', f'{bundle.offer_id} is in another offers file')
            self.offers += offers
            return offers
        if item.role == Role.SCENARIO:
            self.scenarios.append(Scenario.from_json(text))
            return self.scenarios[-1:]
        if item.role == Role.SPLITS:
            if self.splits is not None:
                raise problem('', 'duplicate_id', 'a run has one split manifest')
            self.splits = SplitManifest.from_json(text)
            return [self.splits]
        kind, store = {Role.CASES: (EvaluationCase, self.cases), Role.GOLD: (GoldRecord, self.gold),
                       Role.REPLAY: (ReplayRow, self.replay), Role.VERIFIED: (VerifiedOffer, self.verified),
                       Role.PAIRS: (PairRow, self.pairs),
                       Role.SUMMARY_CHECKS: (SummaryCheck, self.summary_checks)}[item.role]
        rows = _jsonl(kind, text)
        store += rows
        return rows


def _data_flow(inputs: _Inputs) -> Table:
    """Records in, records left out and why, raw against unique."""
    table = Table('data_flow', ('split', 'kind', 'records', 'excluded', 'scored', 'property_groups',
                                'unique_texts', 'without_expected_values', 'exclusion_reasons', 'sources',
                                'conditions'))
    texts = {case.request.input_id: normalized_text(case.request.text.text)
             for case in inputs.cases if case.request.text}
    kinds = {bundle.offer_id: 'offer' for bundle in inputs.offers}
    kinds |= {case.request.input_id: 'text' for case in inputs.cases}
    labeled = {record.item_id for record in inputs.gold}
    rows: dict[tuple[str, str], list] = {}
    for item in inputs.splits.items if inputs.splits else ():
        rows.setdefault((item.split.value, kinds.get(item.item_id, 'not_supplied')), []).append(item)
    for (split, kind), items in sorted(rows.items()):
        kept = [item for item in items if item.excluded_reason is None]
        reasons = Counter(item.excluded_reason for item in items if item.excluded_reason is not None)
        conditions = Counter(name for item in kept for name in item.conditions)
        table.add(split, kind, len(items), len(items) - len(kept), len(kept) if kind != 'not_supplied' else 0,
                  len({item.group_id for item in kept}),
                  len({texts[item.item_id] for item in kept if item.item_id in texts}) if kind == 'text' else None,
                  sum(item.item_id not in labeled for item in kept) if kind == 'text' else None,
                  '; '.join(f'{name}: {count}' for name, count in sorted(reasons.items())) or 'none',
                  sorted({item.source_id for item in items}),
                  '; '.join(f'{name}: {count}' for name, count in sorted(conditions.items())) or 'none')
    return table


def _provenance(manifest: Manifest, digest: str, inputs: _Inputs) -> Table:
    table = Table('provenance', ('kind', 'name', 'value'))
    protocol = manifest.protocol
    table.add('manifest', manifest.manifest_id, digest)
    for name in ('protocol_version', 'frozen_at', 'code_sha', 'main_endpoint', 'evaluate_split', 'top_k',
                 'confident_from'):
        value = getattr(protocol, name)
        table.add('protocol', name, 'not recorded' if value is None else value)
    table.add('protocol', 'seed', manifest.seed)
    table.add('protocol', 'bootstrap_resamples', manifest.bootstrap_resamples)
    for i, text in enumerate(protocol.deviations, 1):
        table.add('deviation', i, text)
    for item in manifest.inputs:
        table.add('input', f'{item.role} {item.path}', item.sha256)
    configurations = {(row.system_id, row.result.task.value, row.result.provider.to_json()) for row in inputs.replay}
    for system, task, configuration in sorted(configurations):
        table.add('system', f'{system} {task}', configuration)
    return table


def _missing(inputs: _Inputs, offers: Sequence[OfferBundle]) -> list[Metric]:
    """Say plainly which questions this run cannot answer."""
    absent = []
    if not inputs.cases:
        absent += [unavailable(name, 'No stored evidence results in this run', unit) for name, unit in (
            ('main_endpoint', 'share'), ('macro_f1', 'f1'), ('confident_wrong', 'share'), ('latency_p50', 'ms'),
            ('cost_per_1000_valid', 'currency'))]
    if not offers or not inputs.scenarios:
        absent += [unavailable(name, 'The run needs a scenario and offers in the evaluated split', unit)
                   for name, unit in (
            ('false_affordability', 'share'), ('top_choice_changed', 'share'), ('mean_regret', 'idr_per_month'))]
    absent.append(unavailable('renter_preference', 'No blinded renter judgments were collected'))
    absent.append(unavailable('combined_pipeline_eligibility',
                              'No run feeds extracted claims through to the shortlist'))
    return absent


def _metric_table(metrics: Sequence[Metric]) -> Table:
    table = Table('metrics', ('metric', 'value', 'unit', 'numerator', 'denominator', 'groups', 'ci_low', 'ci_high',
                              'unavailable_reason'))
    for m in metrics:
        table.add(m.name, m.value, m.unit, m.numerator, m.denominator, m.groups, m.ci_low, m.ci_high,
                  m.unavailable_reason or '')
    return table


def _limitations(manifest: Manifest, inputs: _Inputs, metrics: Sequence[Metric]) -> tuple[str, ...]:
    notes = list(manifest.limitations)
    if manifest.data_kind == DataKind.SYNTHETIC:
        if manifest.provider_runs == ProviderRuns.RECORDED:
            notes.append('The provider answers are recorded; every other input is invented. The scores describe '
                         'these answers to these texts and say nothing about real listings or renters.')
        else:
            notes.append('Every record is invented. The numbers show that the calculation works and say nothing '
                         'about real listings, providers or renters.')
    groups = [m.groups for m in metrics if m.ci_low is not None and m.groups is not None]
    if groups and min(groups) < FEW_GROUPS:
        notes.append(f'Some intervals rest on only {min(groups)} property groups and are fragile. An interval of '
                     'zero width means that the groups agreed, not that the value is certain.')
    if inputs.scenarios and inputs.offers:
        notes.append('Scenarios reuse the same properties, so counts across scenarios are not independent.')
        notes.append('A different order is a change, not proof of a better recommendation.')
        if not inputs.verified:
            notes.append('No cost was verified outside the listings. Rankings show sensitivity only.')
    if len(manifest.systems) > 1:
        notes.append('Comparisons are exploratory. Intervals are not adjusted for the number of comparisons.')
    return tuple(notes)


def run_manifest(manifest: Path, *, offline: bool, output_dir: Path | None = None) -> EvaluationReport:
    """Evaluate the versioned inputs of ``manifest``.

    ``offline`` is accepted for the command line. Evaluation only replays stored results,
    so there is no online mode: a missing result raises ``ReplayMissError`` either way.
    """
    manifest = Path(manifest)
    data = manifest.read_bytes()
    spec = Manifest.from_json(_decode(data, manifest.name))
    inputs = _Inputs(manifest.parent, spec)
    protocol, digest = spec.protocol, file_digest(data)
    bootstrap = Bootstrap(spec.seed, spec.bootstrap_resamples)

    index: SplitIndex | None = None
    if inputs.splits is not None:
        texts = {case.request.input_id: case.request.text.text for case in inputs.cases if case.request.text}
        index = check_splits(inputs.splits, texts, inputs.offers)
        for case in inputs.cases:
            if case.request.input_id not in index.items:
                raise problem('cases', 'unassigned_item', f'{case.request.input_id} has no split')
    elif inputs.cases or inputs.pairs or inputs.summary_checks:
        raise problem('inputs', 'missing_input', 'cases, pairs and summary checks need a splits input')
    if inputs.cases and not spec.systems:
        raise problem('systems', 'missing_input', 'cases need at least one system')
    if spec.systems and not inputs.cases:
        raise problem('inputs', 'missing_input', 'systems need a cases input')

    metrics: list[Metric] = []
    tables: list[Table] = []
    if inputs.cases:
        answers = match_replay(inputs.cases, inputs.replay, spec.systems, inputs.gold, index)
        tables += score_evidence(answers, inputs.gold, index, protocol, spec.provider_runs, bootstrap, metrics)
    if index is not None:
        for check in inputs.summary_checks:
            if check.item_id not in index.items:
                raise problem('summary_checks', 'unassigned_item', f'{check.item_id} has no split')
        tables.append(score_summaries(inputs.summary_checks, index, protocol, bootstrap, metrics))
        tables.append(score_pairs(inputs.pairs, index, protocol, metrics))
    offer_ids = {bundle.offer_id for bundle in inputs.offers}
    for fact in inputs.verified:
        if fact.offer_id not in offer_ids:
            raise problem('verified', 'unknown_reference', f'{fact.offer_id} is not an offer of this run')
    offers = [bundle for bundle in inputs.offers
              if index is None or index.usable(bundle.offer_id, protocol.evaluate_split)]
    if offers and inputs.scenarios:
        tables += score_decisions(offers, inputs.scenarios, inputs.verified, index, protocol, bootstrap, metrics)
    metrics += _missing(inputs, offers)
    metric_table = _metric_table(metrics)
    tables = [metric_table, _data_flow(inputs), *tables, _provenance(spec, digest, inputs)]
    report = EvaluationReport(
        contract_version=CONTRACT_VERSION, manifest_id=spec.manifest_id, manifest_digest=digest,
        data_kind=spec.data_kind, label=_label(spec), metrics=tuple(metrics), tables={}, charts={},
        limitations=_limitations(spec, inputs, metrics))
    return report if output_dir is None else _write(report, [t for t in tables if t.rows], Path(output_dir))


def _write(report: EvaluationReport, tables: Sequence[Table], folder: Path) -> EvaluationReport:
    by_name = {table.name: table for table in tables}
    charts = {'main_endpoint': interval_chart(
        by_name['metrics'], 'main_endpoint.', 'Exact ordinary rent and billing period',
        'Correct records', report.label)}
    if 'error_coverage' in by_name:
        charts['error_coverage'] = coverage_chart(by_name['error_coverage'], report.label)
    if 'attendance_costs' in by_name:
        charts['attendance_costs'] = attendance_chart(by_name['attendance_costs'], report.label)
    files = {f'tables/{table.name}.csv': table.to_csv(report.data_kind.value) for table in tables}
    files |= {f'charts/{name}.svg': svg for name, svg in charts.items() if svg is not None}
    report = replace(report, tables={table.name: f'tables/{table.name}.csv' for table in tables},
                     charts={name: f'charts/{name}.svg' for name, svg in charts.items() if svg is not None})
    files['report.json'] = report.to_json() + '\n'
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
    return report
