"""The ScaleDown pilot: rules, ScaleDown and Jev on the same invented texts.

    python -m kost_compass.experiments.pilot run --limit 3
    python -m kost_compass.experiments.pilot run --publish
    python -m kost_compass.experiments.pilot report
    python -m kost_compass.experiments.pilot diagnose

``run`` is the only part that uses the network. It sends nothing but the frozen texts
in ``examples/pilot``. ``report`` rebuilds the scores from the published results.
``diagnose`` adds tables that only the machine of the run can build.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import re
import subprocess
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from kost_compass.contracts import (ClaimField, ContractError, DataKind, ErrorCategory, EvidenceResult,
                                    EvidenceStatus, FieldError, Permission, Provider, PublicationScope,
                                    ReplayMissError, SourcePolicy, Store, Task, WorkState, canonical_json,
                                    file_digest, format_idr, parse_json, replay_key, text_digest)
from kost_compass.evaluation import run_manifest
from kost_compass.evaluation.records import EvaluationCase, GoldRecord, ReplayRow
from kost_compass.evidence.pipeline import run_task
from kost_compass.evidence.providers import JevProvider, RulesProvider, ScaleDownProvider
from kost_compass.evidence.providers.normalize import MONEY_FIELDS
from kost_compass.ingest.policy import check_external_processing
from kost_compass.store import open_store

from .scaledown_wire import FIELD_OF, wire

ROOT = Path(__file__).resolve().parents[3]
PILOT = ROOT / 'examples/pilot'
PRIVATE = ROOT / 'var/private/pilot'
TABLES = ROOT / 'docs/experiments/scaledown-pilot'
SEED = 20261226
RESAMPLES = 2000
MAX_ATTEMPTS = 3

COST_CAP = Decimal('2.00')
# Owner's planning rate. The ScaleDown introduction page says "free for December".
SCALEDOWN_PRICE = Decimal('0.05')
# Counted for a call whose cost is not known, and required to be left before every call.
UNKNOWN_COST = Decimal('0.005')
STOP_AFTER_FAILURES = 3

POLICY = SourcePolicy(
    source_id='pilot-synthetic', policy_version='1', reviewed_at=datetime(2026, 12, 26, tzinfo=timezone.utc),
    evidence_url=None, permission_ref='invented-by-project',
    scope='Only the invented texts frozen in examples/pilot, sent to ScaleDown and Jev', acquisition_modes=(),
    allowed_fields=tuple(ClaimField), external_processing=Permission.ALLOWED, retention=Permission.ALLOWED,
    retention_days=None, publication_scope=PublicationScope.REDACTED_TEXT, attribution=None, review_by=None,
    reviewer='project')


class StopRun(RuntimeError):
    """No further outside call may be made in this run."""


@dataclass(frozen=True, slots=True)
class Suite:
    """One evaluation: its frozen inputs and the systems that answer them."""

    name: str
    cases: str
    gold: str
    systems: tuple[str, ...]


SUITES = (Suite('main', 'cases.jsonl', 'gold.jsonl', ('rules', 'scaledown')),
          Suite('overlap', 'overlap-cases.jsonl', 'overlap-gold.jsonl', ('rules', 'scaledown', 'jev')))


def load_frozen(folder: Path = PILOT) -> dict:
    """The freeze record, after checking that no frozen file has changed."""
    frozen = parse_json((folder / 'frozen.json').read_text(encoding='utf-8'))
    changed = [name for name, digest in frozen['files'].items()
               if file_digest((folder / name).read_bytes()) != digest]
    if changed:
        raise ContractError([FieldError('frozen.files', 'digest_mismatch', f'{name} has changed')
                             for name in changed])
    if frozen['data_kind'] != DataKind.SYNTHETIC:
        raise ContractError([FieldError('data_kind', 'mixed_data_kinds', 'the pilot takes invented texts only')])
    return frozen


def load_cases(name: str, folder: Path = PILOT) -> list[EvaluationCase]:
    cases = [EvaluationCase.from_json(line)
             for line in (folder / name).read_text(encoding='utf-8').split('\n') if line]
    for case in cases:
        if case.data_kind != DataKind.SYNTHETIC or case.request.policy_scope != POLICY.source_id:
            raise ContractError([FieldError('request.policy_scope', 'no_basis',
                                            f'{case.request.input_id} is not an invented pilot text')])
    return cases


def read_key(path: Path, name: str) -> str | None:
    """One value of a dotenv file. It is kept in memory only."""
    if not path.exists():
        return None
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        key, found, value = line.partition('=')
        if found and key.strip().removeprefix('export ').strip() == name:
            return value.strip().strip('"\'') or None
    return None


# --- Outside calls ---------------------------------------------------------

class Ledger:
    """Every outside attempt of every run, so that the cost cap covers all of them."""

    def __init__(self, path: Path, cap: Decimal = COST_CAP):
        self.path = path
        self.cap = cap
        self.rows = ([json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                     if path.exists() else [])
        self.spent = sum((Decimal(row['counted_cost']) for row in self.rows), Decimal(0))

    def check(self) -> None:
        if self.spent + UNKNOWN_COST > self.cap:
            raise StopRun(f'estimated cost USD {self.spent} is at the cap of USD {self.cap}')

    def add(self, row: dict) -> None:
        self.spent += Decimal(row['counted_cost'])
        self.rows.append(row)
        with self.path.open('a', encoding='utf-8', newline='\n') as file:
            file.write(json.dumps(row, ensure_ascii=False) + '\n')


def _usage(text: str) -> tuple[int | None, Decimal | None]:
    """Input tokens and cost as the provider reports them."""
    try:
        body = json.loads(text, parse_float=Decimal)
        usage = body.get('usage') or {}
        tokens = usage.get('prompt_tokens', usage.get('input_tokens'))
        cost = usage.get('cost', body.get('cost'))
        return tokens if type(tokens) is int else None, None if cost is None else Decimal(cost)
    except (ValueError, ArithmeticError, AttributeError, TypeError):
        return None, None


class Recorder:
    """Sends one request, keeps both bodies privately and counts the cost. Headers are never kept."""

    def __init__(self, folder: Path, ledger: Ledger, run_id: str, *, secrets: Sequence[str] = (), post=None):
        self.folder = folder
        self.ledger = ledger
        self.run_id = run_id
        self.secrets = secrets
        self.label: tuple[str, str, str] = ('', '', '')
        self.last_ref: str | None = None
        self._post = post

    def __call__(self, url: str, *, headers: dict, json: object, timeout: float):
        import requests

        self.ledger.check()
        system, task, item = self.label
        started = datetime.now(timezone.utc)
        clock = time.perf_counter()
        status, text, error = None, '', None
        try:
            # A redirect could carry the key to another host.
            response = (self._post or requests.post)(url, headers=headers, json=json, timeout=timeout,
                                                     allow_redirects=False)
            status, text = response.status_code, response.text
            return response
        except Exception as problem:
            error = type(problem).__name__
            raise
        finally:
            elapsed = round((time.perf_counter() - clock) * 1000)
            for secret in self.secrets:
                text = text.replace(secret, '[removed]')
            tokens, reported = _usage(text)
            if status is not None and 400 <= status < 500 and status != 408:
                counted = Decimal(0)
            elif system == 'scaledown' and tokens is not None:
                counted = tokens * SCALEDOWN_PRICE / 1_000_000
            else:
                counted = UNKNOWN_COST if reported is None else reported
            name = f'{len(self.ledger.rows) + 1:05d}-{system}-{task}-{item}.json'
            self.last_ref = f'pilot/raw/{name}'
            _write(self.folder / 'raw' / name, _pretty({
                'data_kind': 'synthetic', 'at': started.isoformat(), 'url': url, 'request': json,
                'http_status': status, 'response_text': text, 'error': error}))
            self.ledger.add({'run_id': self.run_id, 'at': started.isoformat(), 'system': system, 'task': task,
                             'item': item, 'http_status': status, 'error': error, 'elapsed_ms': elapsed,
                             'input_tokens': tokens, 'reported_cost': None if reported is None else str(reported),
                             'counted_cost': str(counted)})


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + '.part')
    part.write_text(text, encoding='utf-8', newline='\n')
    part.replace(path)


def _pretty(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + '\n'


def build_systems(recorder: Recorder, scaledown_key: str | None) -> dict[tuple[str, Task], Provider]:
    remote = {'send': recorder, 'save_raw': lambda request, text: recorder.last_ref}
    systems: dict[tuple[str, Task], Provider] = {('rules', task): RulesProvider() for task in Task}
    if scaledown_key:
        systems |= {('scaledown', task): ScaleDownProvider(wire(task), api_key=scaledown_key,
                                                           input_price=SCALEDOWN_PRICE, **remote) for task in Task}
    # The endpoint in jev.py belongs to OpenCode, whose reference asks for an OpenCode key.
    # The TypeSafe key is not one, so it is never sent; the free model is asked without a key.
    systems['jev', Task.CLASSIFY] = JevProvider(**remote)
    return systems


# --- The run ----------------------------------------------------------------

def answer(case: EvaluationCase, provider: Provider, store: Store) -> EvidenceResult:
    """The stored result with its original timing, or a new one."""
    try:
        return store.get_replay(replay_key(case.request, provider.info(case.request.task)))
    except ReplayMissError:
        return run_task(case.request, provider, store=store, max_attempts=MAX_ATTEMPTS)


def execute(cases: dict[str, list[EvaluationCase]], systems: dict[tuple[str, Task], Provider], store: Store,
            recorder: Recorder) -> tuple[dict[str, list[ReplayRow]], dict[str, str]]:
    """Results per suite and, for each system that was stopped, why."""
    rng = random.Random(SEED)
    rows: dict[str, list[ReplayRow]] = {suite.name: [] for suite in SUITES}
    stopped: dict[str, str] = {}
    failures: Counter[str] = Counter()
    for suite in SUITES:
        for case in cases[suite.name]:
            task = case.request.task
            order = [name for name in suite.systems if (name, task) in systems]
            rng.shuffle(order)
            for name in order:
                if name in stopped:
                    continue
                recorder.label = name, task.value, case.request.input_id
                try:
                    result = answer(case, systems[name, task], store)
                except StopRun as stop:
                    stopped |= {other: str(stop) for other in suite.systems if other != 'rules'}
                    continue
                rows[suite.name].append(ReplayRow(data_kind=DataKind.SYNTHETIC, system_id=name, result=result))
                failed = result.status in (WorkState.RETRYABLE, WorkState.TERMINAL)
                failures[name] = failures[name] + 1 if failed else 0
                if result.status == WorkState.DENIED or (
                        result.error and result.error.category == ErrorCategory.RATE_LIMITED):
                    stopped[name] = f'{result.error.category}: {result.error.message}'
                elif failures[name] >= STOP_AFTER_FAILURES:
                    stopped[name] = f'{failures[name]} failures in a row, last: {result.error.message}'
    return rows, stopped


def _git(*args: str) -> str:
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def _code() -> dict:
    package = ROOT / 'src/kost_compass'
    files = [*sorted((package / 'evidence').rglob('*.py')), *sorted((package / 'experiments').glob('*.py')),
             package / 'contracts.py', package / 'jev.py']
    return {'commit': _git('rev-parse', 'HEAD'),
            'uncommitted_changes': bool(_git('status', '--porcelain', '--', 'src')),
            'source_digest': text_digest(canonical_json(
                {path.relative_to(ROOT).as_posix(): file_digest(path.read_bytes()) for path in files}))}


def run(*, run_id: str, limit: int | None, items: Sequence[str], publish: bool, env_file: Path) -> dict:
    frozen = load_frozen()
    allowed = check_external_processing(POLICY, now=datetime.now(timezone.utc))
    if not allowed:
        raise SystemExit(allowed.message)
    cases = {suite.name: load_cases(suite.cases) for suite in SUITES}
    if limit is not None or items:
        if publish:
            raise SystemExit('only a run over every text can be published')
        wanted = set(items) or {f'pilot-{n:02d}' for n in range(1, limit + 1)} | {
            f'packet-{n:02d}' for n in range(1, limit + 1)}
        cases = {name: [c for c in rows if c.request.input_id in wanted] for name, rows in cases.items()}

    PRIVATE.mkdir(parents=True, exist_ok=True)
    # Raw replies stay out of Git even where the repository does not ignore var/ yet.
    (PRIVATE.parent / '.gitignore').write_text('*\n', encoding='utf-8')
    key = read_key(env_file, 'SCALEDOWN_API_KEY')
    ledger = Ledger(PRIVATE / 'attempts.jsonl')
    recorder = Recorder(PRIVATE, ledger, run_id, secrets=(key,) if key else ())
    systems = build_systems(recorder, key)
    code, started, before = _code(), datetime.now(timezone.utc), len(ledger.rows)
    with open_store(PRIVATE / f'{run_id}.sqlite') as store:
        rows, stopped = execute(cases, systems, store, recorder)
    if not key:
        stopped['scaledown'] = 'no ScaleDown key'

    mine = [row for row in ledger.rows if row['run_id'] == run_id]
    manifest = {
        'run_version': '1', 'run_id': run_id, 'data_kind': 'synthetic',
        'started_at': started.isoformat(), 'finished_at': datetime.now(timezone.utc).isoformat(),
        'inputs_frozen_at': frozen['frozen_at'], 'inputs': frozen['files'], 'code': code,
        'policy': POLICY.to_dict(), 'workers': 1, 'max_attempts': MAX_ATTEMPTS, 'order_seed': SEED,
        'configurations': {f'{name} {task}': systems[name, task].info(task).to_dict()
                           for name, task in sorted(systems)},
        'price': {'scaledown_usd_per_million_input_tokens': str(SCALEDOWN_PRICE),
                  'basis': 'owner planning rate; the provider introduction page says free for December'},
        'cost_cap_usd': str(COST_CAP),
        'outside_attempts_this_start': len(ledger.rows) - before,
        'attempts': _attempts(mine), 'counted_cost_usd_this_run': str(_sum(mine, 'counted_cost')),
        'counted_cost_usd_all_runs': str(ledger.spent), 'outside_attempts_all_runs': len(ledger.rows),
        'stopped': stopped,
        'results': {suite.name: _statuses(rows[suite.name]) for suite in SUITES},
    }
    _write(PRIVATE / f'{run_id}.run.json', _pretty(manifest))
    if publish:
        publish_results(PILOT / 'results', rows, cases, manifest)
    return manifest


def _sum(rows: Iterable[dict], name: str) -> Decimal | None:
    values = [row[name] for row in rows]
    return None if None in values else sum(map(Decimal, values), Decimal(0))


def _attempts(rows: Sequence[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        groups.setdefault((row['system'], row['task']), []).append(row)
    return [{'system': system, 'task': task, 'attempts': len(group),
             'http_status': dict(sorted(Counter(str(row['http_status'] or row['error']) for row in group).items())),
             'input_tokens': None if any(row['input_tokens'] is None for row in group)
             else sum(row['input_tokens'] for row in group),
             'counted_cost_usd': str(_sum(group, 'counted_cost')),
             'provider_reported_cost_usd': None if (cost := _sum(group, 'reported_cost')) is None else str(cost)}
            for (system, task), group in sorted(groups.items())]


def _statuses(rows: Sequence[ReplayRow]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {}
    for row in rows:
        result = row.result
        name = result.status.value + (f':{result.error.category}' if result.error else '')
        counts.setdefault(f'{row.system_id} {result.task}', Counter())[name] += 1
    return {name: dict(sorted(count.items())) for name, count in sorted(counts.items())}


# --- Published results and tables --------------------------------------------

def publish_results(folder: Path, rows: dict[str, list[ReplayRow]], cases: dict[str, list[EvaluationCase]],
                    run_record: dict) -> None:
    """Validated results without raw replies, and one evaluation manifest per suite.

    A system is scored on a task only when it answered every case of it.
    """
    frozen = run_record['inputs']
    for suite in SUITES:
        asked = Counter(case.request.task for case in cases[suite.name])
        given = Counter((row.system_id, row.result.task) for row in rows[suite.name])
        systems = [(name, [task for task in asked if given[name, task] == asked[task]]) for name in suite.systems]
        kept = {(name, task) for name, tasks in systems for task in tasks}
        text = ''.join(json.dumps(row.to_dict(), ensure_ascii=False) + '\n'
                       for row in sorted(rows[suite.name], key=lambda r: (r.system_id, r.result.task, r.result.input_id))
                       if (row.system_id, row.result.task) in kept)
        _write(folder / f'{suite.name}-replay.jsonl', text)
        inputs = [('splits', 'splits.json'), ('cases', suite.cases), ('gold', suite.gold)]
        _write(folder / f'{suite.name}.json', _pretty({
            'manifest_version': '1.0', 'manifest_id': f'scaledown-pilot-{suite.name}', 'data_kind': 'synthetic',
            'seed': SEED, 'bootstrap_resamples': RESAMPLES, 'provider_runs': 'recorded',
            'systems': [{'system_id': name, 'tasks': tasks} for name, tasks in systems if tasks],
            'protocol': {'evaluate_split': 'challenge', 'frozen_at': run_record['inputs_frozen_at'],
                         'code_sha': run_record['code']['commit']},
            'inputs': [{'role': role, 'path': f'../{name}', 'sha256': frozen[name]} for role, name in inputs]
            + [{'role': 'replay', 'path': f'{suite.name}-replay.jsonl', 'sha256': file_digest(text.encode())}],
            'limitations': ['Texts and expected values were invented by the project. Provider answers, times and '
                            'token counts are real responses to those invented texts.']}))
    _write(folder / 'run.json', _pretty(run_record))


_CONFLICT_WORDS = re.compile(r'\b(?:bertentangan|berbeda|perbedaan|konflik|tidak konsisten|kontradiksi)\b', re.I)
_SENTENCE_END = re.compile(r'[.!?](?=\s|$)')


def summary_checks(cases: Sequence[EvaluationCase], rows: Sequence[ReplayRow]) -> list[dict]:
    """Mechanical checks of each summary. They do not replace a human reading."""
    claims = {case.request.input_id: case.request.claims for case in cases if case.request.task == Task.SUMMARIZE}
    checks = []
    for row in rows:
        result = row.result
        if result.task != Task.SUMMARIZE:
            continue
        facts = claims[result.input_id]
        amounts = sorted({c.normalized_value for c in facts if c.field in MONEY_FIELDS
                          and c.unit != 'rent_multiple' and c.normalized_value})
        text = result.summary.text if result.summary else ''
        flat = text.replace('\u00a0', ' ')
        checks.append({
            'system': row.system_id, 'packet': result.input_id, 'status': result.status.value,
            'error': result.error.category.value if result.error else '',
            'amounts_given': len(amounts),
            'amounts_repeated': sum(format_idr(a)[2:] in flat for a in amounts) if text else None,
            'has_conflict': any(c.status == EvidenceStatus.CONFLICTING for c in facts),
            'conflict_word': bool(_CONFLICT_WORDS.search(text)) if text else None,
            'sentences': len(_SENTENCE_END.findall(text)) if text else None,
            'has_question': '?' in text if text else None,
            'words': len(text.split()) if text else None, 'text': text})
    return checks


def _csv(rows: Sequence[dict]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, ['data_kind', *rows[0]], lineterminator='\n')
    writer.writeheader()
    writer.writerows({'data_kind': 'synthetic', **{k: 'unavailable' if v is None else v for k, v in row.items()}}
                     for row in rows)
    return out.getvalue()


def report(results: Path = PILOT / 'results', output: Path = TABLES) -> None:
    """Rebuild every table from the published results. No network, no key."""
    load_frozen(results.parent)
    for suite in SUITES:
        run_manifest(results / f'{suite.name}.json', offline=True, output_dir=output / suite.name)
    rows = [ReplayRow.from_json(line) for line in
            (results / 'main-replay.jsonl').read_text(encoding='utf-8').split('\n') if line]
    _write(output / 'summary_checks.csv', _csv(summary_checks(load_cases('cases.jsonl', results.parent), rows)))


def span_diagnosis(run_id: str, private: Path = PRIVATE) -> list[dict]:
    """What ScaleDown Extract returned before this project read any value from it.

    ``located`` counts the expected values whose words the provider pointed at under the right
    name. A located value can still be missing from the scores: then our own reading of the
    span lost it. One span that is not a literal quote makes the pipeline refuse the answer.
    """
    gold = {record.item_id: record.values for record in map(
        GoldRecord.from_json, filter(None, (PILOT / 'gold.jsonl').read_text(encoding='utf-8').split('\n')))}
    rows = []
    for number, row in enumerate(Ledger(private / 'attempts.jsonl').rows, 1):
        if (row['run_id'], row['system'], row['task'], row['http_status']) != (run_id, 'scaledown', 'extract', 200):
            continue
        raw = json.loads((private / 'raw' / f'{number:05d}-scaledown-extract-{row["item"]}.json')
                         .read_text(encoding='utf-8'))
        text = raw['request']['messages'][-1]['content']
        entities = json.loads(json.loads(raw['response_text'])['choices'][0]['message']['content'])['entities']
        expected = gold[row['item']]
        missed = [value for value in expected if not any(
            FIELD_OF[e['type']] == value.field and e['text'] in text and e['start'] < value.end
            and value.start < e['end'] for e in entities)]
        rows.append({'item': row['item'], 'spans': len(entities), 'expected': len(expected),
                     'located': len(expected) - len(missed),
                     'not_located': ' | '.join(f'{value.field}: {value.quote}' for value in missed),
                     'literal': sum(e['text'] in text for e in entities),
                     'at_offsets': sum(text[e['start']:e['end']] == e['text'] for e in entities),
                     'not_in_text': ' | '.join(e['text'] for e in entities if e['text'] not in text)})
    return rows


def diagnose(run_id: str) -> None:
    """Tables that need the private folder of the run: one row per attempt and per extraction."""
    attempts = [{key: value for key, value in row.items() if key != 'run_id'}
                for row in Ledger(PRIVATE / 'attempts.jsonl').rows if row['run_id'] == run_id]
    _write(TABLES / 'attempts.csv', _csv(attempts))
    _write(TABLES / 'extract_spans.csv', _csv(span_diagnosis(run_id)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='python -m kost_compass.experiments.pilot',
                                     description='ScaleDown pilot on invented Indonesian texts')
    commands = parser.add_subparsers(dest='command', required=True)
    live = commands.add_parser('run', help='call the providers; finished work is not repeated')
    live.add_argument('--run-id', default='pilot-1')
    live.add_argument('--limit', type=int, help='only the first N texts and claim packets')
    live.add_argument('--items', nargs='*', default=(), help='only these input IDs')
    live.add_argument('--publish', action='store_true', help='write validated results to examples/pilot/results')
    live.add_argument('--env-file', type=Path, default=ROOT / '.env')
    commands.add_parser('report', help='rebuild the tables offline')
    private = commands.add_parser('diagnose', help='tables of attempts and returned spans, from the private files')
    private.add_argument('--run-id', default='pilot-1')
    args = parser.parse_args(argv)
    if args.command == 'diagnose':
        diagnose(args.run_id)
        return 0
    if args.command == 'report':
        report()
        return 0
    outcome = run(run_id=args.run_id, limit=args.limit, items=args.items, publish=args.publish,
                  env_file=args.env_file)
    print(_pretty({key: outcome[key] for key in (
        'run_id', 'attempts', 'results', 'stopped', 'counted_cost_usd_all_runs')}), end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
