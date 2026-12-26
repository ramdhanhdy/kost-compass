"""SQLite implementation of ``contracts.Store``.

One connection, guarded by a lock so the web app may call it from worker threads.
Every write is one ``BEGIN IMMEDIATE`` transaction.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import permutations
from pathlib import Path
import sqlite3
import threading
from typing import Self

from ..contracts import (
    Assumption, ClassificationField, ContractError, DataKind, ErrorCategory, EvidenceResult,
    EvidenceStatus, FieldError, Observation, OfferBundle, OfferVersion, RedactedText, ReplayMissError,
    ResolutionEdge, ReviewDecision, Run, Scenario, Sighting, SightingOutcome, SourcePolicy,
    StaleVersionError, Task, TaskRequest, WorkItem, WorkState, canonical_json,
)
from .migrations import MIGRATIONS

# The newest sighting of each (offer, version).
_PER_VERSION = '''SELECT offer_id, version, data_kind, bundle, row_number() OVER (
    PARTITION BY offer_id, version ORDER BY observed_at DESC, seq DESC) AS n FROM sightings'''
# The newest sighting of each offer's highest version.
_PER_OFFER = '''SELECT offer_id, data_kind, bundle, row_number() OVER (
    PARTITION BY offer_id ORDER BY version DESC, observed_at DESC, seq DESC) AS n FROM sightings'''

_WORK_COLUMNS = 'run_id, key, state, attempts, lease_expires_at, error_category'


def _error(path: str, code: str, message: str) -> ContractError:
    return ContractError([FieldError(path, code, message)])


def _stamp(moment: datetime, path: str) -> str:
    """UTC text of fixed width, so that string order is time order."""
    if moment.utcoffset() is None:
        raise _error(path, 'missing_offset', 'must include a UTC offset')
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _terms(offer: OfferVersion) -> str:
    """The price and terms of an offer, without IDs, evidence links or versions.

    Two offers with the same text are the same version. Observed and inferred are
    both simply known; unknown, conflicting and not applicable stay distinct.
    """
    def status(value: EvidenceStatus) -> str:
        known = (EvidenceStatus.OBSERVED, EvidenceStatus.INFERRED, EvidenceStatus.USER_ASSUMED)
        return 'known' if value in known else value.value

    by_id = {charge.charge_id: charge for charge in offer.charges}
    charges = []
    for charge in offer.charges:
        data = charge.to_dict()
        for name in ('charge_id', 'offer_version', 'claim_ids', 'assumption_id'):
            del data[name]
        data['status'] = status(charge.status)
        if charge.included_in is not None:
            parent = by_id[charge.included_in]
            data['included_in'] = [parent.category.value, parent.from_month]
        charges.append(canonical_json(data))
    interval, commitment, availability = offer.billing_interval, offer.minimum_commitment, offer.availability
    return canonical_json({
        'charges': sorted(charges),
        'billing_interval': [interval.months, status(interval.status)],
        'minimum_commitment': [commitment.months, status(commitment.status)],
        'availability': [availability.state.value, status(availability.status)],
        'effective': [day and day.isoformat() for day in (offer.effective_from, offer.effective_to)],
    })


def _classify_digests(text: RedactedText) -> Iterator[str]:
    """The input digest of every possible classify request on this text.

    A cached classification cites no text and may carry any input ID. Its digest
    covers the text and the ordered question list, which the result does not keep.
    """
    request = TaskRequest(task=Task.CLASSIFY, input_id=text.text_id, policy_scope='purge', text=text,
                          questions=tuple(ClassificationField))
    for count in range(1, len(ClassificationField) + 1):
        for questions in permutations(ClassificationField, count):
            yield replace(request, questions=questions).input_digest


def _numbered(bundle: OfferBundle, version: int, supersedes: int | None) -> OfferBundle:
    return replace(bundle, offer=bundle.offer.with_version(version, supersedes))


class SqliteStore:
    """Use ``kost_compass.store.open_store`` to build one."""

    def __init__(self, path: Path | None = None):
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(':memory:' if path is None else str(path),
                                   isolation_level=None, check_same_thread=False)
        try:
            # Purged private content is overwritten, not only unlinked.
            self._db.execute('PRAGMA secure_delete = ON')
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def schema_version(self) -> int:
        return self._one('PRAGMA user_version')[0]

    def _migrate(self) -> None:
        latest = MIGRATIONS[-1][0]
        current = self.schema_version()
        if current > latest:
            raise _error('schema_version', 'unsupported_version',
                         f'database has schema {current}; this build reads up to {latest}')
        for number, statements in MIGRATIONS:
            if number <= current:
                continue
            with self._write() as db:
                # Another process may have migrated while this one waited for the lock.
                if db.execute('PRAGMA user_version').fetchone()[0] >= number:
                    continue
                for statement in statements:
                    db.execute(statement)
                db.execute(f'PRAGMA user_version = {int(number)}')

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute('BEGIN IMMEDIATE')
            try:
                yield self._db
                self._db.execute('COMMIT')
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute('ROLLBACK')
                raise

    def _one(self, sql: str, parameters: Sequence[object] = ()) -> tuple | None:
        with self._lock:
            return self._db.execute(sql, parameters).fetchone()

    def _all(self, sql: str, parameters: Sequence[object] = ()) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, parameters).fetchall()

    # --- Policies ---------------------------------------------------------

    def put_policy(self, policy: SourcePolicy) -> None:
        body = policy.to_json()
        with self._write() as db:
            latest = db.execute('SELECT body FROM policies WHERE source_id = ? ORDER BY seq DESC LIMIT 1',
                                (policy.source_id,)).fetchone()
            if latest is None or latest[0] != body:
                db.execute('INSERT INTO policies (source_id, body) VALUES (?, ?)', (policy.source_id, body))

    def get_policy(self, source_id: str) -> SourcePolicy | None:
        row = self._one('SELECT body FROM policies WHERE source_id = ? ORDER BY seq DESC LIMIT 1', (source_id,))
        return SourcePolicy.from_json(row[0]) if row else None

    # --- Offers -----------------------------------------------------------

    def record_sighting(self, bundle: OfferBundle) -> Sighting:
        offer = bundle.offer
        current: Observation = next(o for o in bundle.observations if o.observation_id == offer.observation_id)
        offer_id, source_id, key = offer.offer_id, current.source_id, offer.source_offer_key
        terms = _terms(offer)
        with self._write() as db:
            other = db.execute('SELECT offer_id FROM sightings WHERE source_id = ? AND offer_key = ? '
                               'AND offer_id != ? LIMIT 1', (source_id, key, offer_id)).fetchone()
            if other:
                raise _error('offer.offer_id', 'identity_conflict',
                             f'this source offer key already belongs to offer {other[0]}')
            known = db.execute('SELECT source_id, offer_key, data_kind FROM sightings WHERE offer_id = ? LIMIT 1',
                               (offer_id,)).fetchone()
            if known and known[:2] != (source_id, key):
                raise _error('offer.offer_id', 'identity_conflict',
                             'this offer ID already belongs to another source offer key')
            if known and known[2] != bundle.data_kind:
                raise _error('data_kind', 'mixed_data_kinds', f'offer {offer_id} is {known[2]}')

            added = False
            for observation in bundle.observations:
                body = observation.to_json()
                stored = db.execute('SELECT body FROM observations WHERE observation_id = ?',
                                    (observation.observation_id,)).fetchone()
                if stored is None:
                    db.execute('INSERT INTO observations VALUES (?, ?)', (observation.observation_id, body))
                    added = True
                elif stored[0] != body:
                    raise _error('observations', 'immutable_observation',
                                 f'observation {observation.observation_id} was recorded with other content')

            # An observation already recorded with these terms is a rerun or a later
            # enrichment of that version, even when a newer version exists. This keeps
            # a resumed batch from creating versions again.
            match = db.execute(
                'SELECT version, bundle FROM sightings WHERE offer_id = ? AND observation_id = ? AND terms = ? '
                'ORDER BY version DESC, seq DESC', (offer_id, current.observation_id, terms)).fetchone()
            latest = db.execute('SELECT version, terms, bundle FROM sightings WHERE offer_id = ? '
                                'ORDER BY version DESC, seq DESC LIMIT 1', (offer_id,)).fetchone()
            outcome = SightingOutcome.UNCHANGED
            if match:
                version, sibling = match
            elif latest and latest[1] == terms:
                version, sibling = latest[0], latest[2]
            else:
                version, sibling = (latest[0] + 1 if latest else 1), None
                outcome = SightingOutcome.NEW_VERSION if latest else SightingOutcome.CREATED
            if sibling is None:
                numbered = _numbered(bundle, version, latest[0] if latest else None)
            else:
                numbered = _numbered(bundle, version, OfferBundle.from_json(sibling).offer.supersedes)
            body = numbered.to_json()
            if not db.execute('SELECT 1 FROM sightings WHERE offer_id = ? AND version = ? AND bundle = ?',
                              (offer_id, version, body)).fetchone():
                db.execute(
                    'INSERT INTO sightings (offer_id, version, source_id, offer_key, data_kind, observation_id, '
                    'observed_at, terms, bundle) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (offer_id, version, source_id, key, bundle.data_kind.value, current.observation_id,
                     _stamp(current.observed_at, 'observations.observed_at'), terms, body))
        return Sighting(offer_id=offer_id, version=version, outcome=outcome, observation_added=added)

    def get_offer(self, offer_id: str, version: int | None = None) -> OfferBundle | None:
        sql, parameters = 'SELECT bundle FROM sightings WHERE offer_id = ?', [offer_id]
        if version is not None:
            sql += ' AND version = ?'
            parameters.append(version)
        row = self._one(sql + ' ORDER BY version DESC, observed_at DESC, seq DESC LIMIT 1', parameters)
        return OfferBundle.from_json(row[0]) if row else None

    def list_offers(self, *, data_kind: DataKind | None = None) -> tuple[OfferBundle, ...]:
        sql, parameters = f'SELECT bundle FROM ({_PER_OFFER}) WHERE n = 1', []
        if data_kind is not None:
            sql += ' AND data_kind = ?'
            parameters.append(data_kind.value)
        return tuple(OfferBundle.from_json(row[0]) for row in self._all(sql + ' ORDER BY offer_id', parameters))

    def offer_history(self, offer_id: str) -> tuple[OfferBundle, ...]:
        rows = self._all(f'SELECT bundle FROM ({_PER_VERSION} WHERE offer_id = ?) WHERE n = 1 ORDER BY version',
                         (offer_id,))
        return tuple(OfferBundle.from_json(row[0]) for row in rows)

    def purge_observation(self, observation_id: str) -> dict[str, int]:
        """Delete an observation and everything derived from it.

        A stored bundle that carries the observation is deleted whole. Cached results
        are found by the IDs, text digests and input digests they carry. Files named by
        ``private_artifact_ref`` or ``raw_artifact_ref`` are not the store's to delete.
        """
        with self._write() as db:
            rows = db.execute(
                "SELECT seq, offer_id, version, bundle FROM sightings WHERE EXISTS ("
                "SELECT 1 FROM json_each(bundle, '$.observations') "
                "WHERE json_extract(value, '$.observation_id') = ?)", (observation_id,)).fetchall()
            claim_ids: set[str] = set()
            text_ids: set[str] = set()
            digests: set[str] = set()
            texts: dict[str, RedactedText] = {}
            for row in rows:
                bundle = OfferBundle.from_json(row[3])
                for text in bundle.texts:
                    if text.observation_id == observation_id:
                        text_ids.add(text.text_id)
                        digests.add(text.sha256)
                        texts[text.sha256] = text
                for claim in bundle.claims:
                    if claim.observation_id != observation_id:
                        continue
                    claim_ids.add(claim.claim_id)
                    if claim.evidence_ref.text_id is not None:
                        text_ids.add(claim.evidence_ref.text_id)
                        digests.add(claim.evidence_ref.sha256)
            db.executemany('DELETE FROM sightings WHERE seq = ?', [(row[0],) for row in rows])
            versions = sum(
                not db.execute('SELECT 1 FROM sightings WHERE offer_id = ? AND version = ?', pair).fetchone()
                for pair in {(row[1], row[2]) for row in rows})

            classified = {digest for text in texts.values() for digest in _classify_digests(text)}
            replays = []
            for key, body in db.execute('SELECT replay_key, body FROM replays').fetchall():
                result = EvidenceResult.from_json(body)
                refs = [c.evidence_ref for c in (*result.claims, *result.classifications) if c.evidence_ref]
                cited = set(result.summary.claim_ids) if result.summary else set()
                if (result.input_id in text_ids or result.input_id in claim_ids
                        or result.input_id == observation_id
                        or result.input_digest in classified
                        or any(c.observation_id == observation_id for c in result.claims)
                        or any(r.text_id in text_ids or r.sha256 in digests for r in refs)
                        or cited & claim_ids):
                    replays.append((key,))
                    claim_ids.update(c.claim_id for c in result.claims if c.observation_id == observation_id)
            db.executemany('DELETE FROM replays WHERE replay_key = ?', replays)

            reviews = db.executemany('DELETE FROM reviews WHERE claim_id = ?',
                                     [(claim_id,) for claim_id in claim_ids]).rowcount
            edges = db.execute('DELETE FROM edges WHERE left_observation_id = ? OR right_observation_id = ?',
                               (observation_id, observation_id)).rowcount
            observations = db.execute('DELETE FROM observations WHERE observation_id = ?',
                                      (observation_id,)).rowcount
        return {'observations': observations, 'sightings': len(rows), 'offer_versions': versions,
                'claims': len(claim_ids), 'texts': len(text_ids), 'reviews': max(reviews, 0),
                'edges': edges, 'replays': len(replays)}

    # --- Scenarios and overrides ------------------------------------------

    def save_scenario(self, scenario: Scenario) -> None:
        body = scenario.to_json()
        with self._write() as db:
            stored = db.execute('SELECT body FROM scenarios WHERE scenario_id = ? AND version = ?',
                                (scenario.scenario_id, scenario.version)).fetchone()
            if stored is None:
                db.execute('INSERT INTO scenarios VALUES (?, ?, ?)', (scenario.scenario_id, scenario.version, body))
            elif stored[0] != body:
                raise StaleVersionError(
                    f'scenario {scenario.scenario_id} version {scenario.version} already has other content')

    def get_scenario(self, scenario_id: str, version: int | None = None) -> Scenario | None:
        sql, parameters = 'SELECT body FROM scenarios WHERE scenario_id = ?', [scenario_id]
        if version is not None:
            sql += ' AND version = ?'
            parameters.append(version)
        row = self._one(sql + ' ORDER BY version DESC LIMIT 1', parameters)
        return Scenario.from_json(row[0]) if row else None

    def set_override(self, scenario_id: str, assumption: Assumption) -> None:
        body = assumption.to_json()
        at = _stamp(assumption.created_at, 'created_at')
        with self._write() as db:
            if db.execute('SELECT 1 FROM overrides WHERE scenario_id = ? AND body = ? AND ended_at IS NULL',
                          (scenario_id, body)).fetchone():
                return
            # Same target, or same ID: an ID must name one active override so reset is exact.
            db.execute(
                "UPDATE overrides SET ended_at = ?, ended_by = 'replaced' WHERE scenario_id = ? "
                'AND ended_at IS NULL AND (assumption_id = ? OR (offer_id IS ? AND field = ? AND key IS ?))',
                (at, scenario_id, assumption.assumption_id, assumption.offer_id, assumption.field.value,
                 assumption.key))
            db.execute(
                'INSERT INTO overrides (scenario_id, assumption_id, offer_id, field, key, body) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (scenario_id, assumption.assumption_id, assumption.offer_id, assumption.field.value,
                 assumption.key, body))

    def reset_override(self, scenario_id: str, assumption_id: str, *, at: datetime) -> bool:
        stamp = _stamp(at, 'at')
        with self._write() as db:
            return db.execute(
                "UPDATE overrides SET ended_at = ?, ended_by = 'reset' "
                'WHERE scenario_id = ? AND assumption_id = ? AND ended_at IS NULL',
                (stamp, scenario_id, assumption_id)).rowcount > 0

    def list_overrides(self, scenario_id: str) -> tuple[Assumption, ...]:
        rows = self._all('SELECT body FROM overrides WHERE scenario_id = ? AND ended_at IS NULL ORDER BY seq',
                         (scenario_id,))
        return tuple(Assumption.from_json(row[0]) for row in rows)

    # --- Review and matching ----------------------------------------------

    def claim_version(self, claim_id: str) -> int:
        return 1 + self._one('SELECT count(*) FROM reviews WHERE claim_id = ?', (claim_id,))[0]

    def add_review(self, decision: ReviewDecision) -> int:
        with self._write() as db:
            current = self.claim_version(decision.claim_id)
            if decision.claim_version != current:
                raise StaleVersionError(
                    f'claim {decision.claim_id} is at version {current}, not {decision.claim_version}')
            if db.execute('SELECT 1 FROM reviews WHERE decision_id = ?', (decision.decision_id,)).fetchone():
                raise _error('decision_id', 'duplicate_id', f'{decision.decision_id} is already recorded')
            db.execute('INSERT INTO reviews (decision_id, claim_id, body) VALUES (?, ?, ?)',
                       (decision.decision_id, decision.claim_id, decision.to_json()))
        return current + 1

    def list_reviews(self, claim_id: str) -> tuple[ReviewDecision, ...]:
        rows = self._all('SELECT body FROM reviews WHERE claim_id = ? ORDER BY seq', (claim_id,))
        return tuple(ReviewDecision.from_json(row[0]) for row in rows)

    def add_edge(self, edge: ResolutionEdge) -> None:
        body = edge.to_json()
        with self._write() as db:
            stored = db.execute('SELECT body FROM edges WHERE edge_id = ?', (edge.edge_id,)).fetchone()
            if stored is None:
                db.execute(
                    'INSERT INTO edges (edge_id, left_observation_id, right_observation_id, supersedes, body) '
                    'VALUES (?, ?, ?, ?, ?)',
                    (edge.edge_id, edge.left_observation_id, edge.right_observation_id, edge.supersedes, body))
            elif stored[0] != body:
                raise _error('edge_id', 'duplicate_id', f'{edge.edge_id} already has other content')

    def list_edges(self, *, include_superseded: bool = False) -> tuple[ResolutionEdge, ...]:
        where = '' if include_superseded else (
            ' WHERE edge_id NOT IN (SELECT supersedes FROM edges WHERE supersedes IS NOT NULL)')
        rows = self._all(f'SELECT body FROM edges{where} ORDER BY seq')
        return tuple(ResolutionEdge.from_json(row[0]) for row in rows)

    # --- Runs and work ----------------------------------------------------

    def save_run(self, run: Run) -> None:
        with self._write() as db:
            db.execute('INSERT INTO runs VALUES (?, ?) ON CONFLICT (run_id) DO UPDATE SET body = excluded.body',
                       (run.run_id, run.to_json()))

    def get_run(self, run_id: str) -> Run | None:
        row = self._one('SELECT body FROM runs WHERE run_id = ?', (run_id,))
        return Run.from_json(row[0]) if row else None

    def enqueue_work(self, run_id: str, keys: Sequence[str]) -> int:
        with self._write() as db:
            return sum(db.execute(
                'INSERT OR IGNORE INTO work (run_id, key, state, attempts) VALUES (?, ?, ?, 0)',
                (run_id, key, WorkState.QUEUED.value)).rowcount for key in keys)

    def claim_work(self, run_id: str, *, now: datetime, lease_seconds: int) -> WorkItem | None:
        stamp = _stamp(now, 'now')
        expires = _stamp(now + timedelta(seconds=lease_seconds), 'now')
        with self._write() as db:
            # Fewest attempts first, so one failing item cannot starve the queue.
            row = db.execute(
                'SELECT seq, key, attempts FROM work WHERE run_id = ? AND (state IN (?, ?) '
                'OR (state = ? AND lease_expires_at <= ?)) ORDER BY attempts, seq LIMIT 1',
                (run_id, WorkState.QUEUED.value, WorkState.RETRYABLE.value, WorkState.RUNNING.value,
                 stamp)).fetchone()
            if row is None:
                return None
            seq, key, attempts = row
            db.execute('UPDATE work SET state = ?, attempts = ?, lease_expires_at = ?, error_category = NULL '
                       'WHERE seq = ?', (WorkState.RUNNING.value, attempts + 1, expires, seq))
        return WorkItem(run_id=run_id, key=key, state=WorkState.RUNNING, attempts=attempts + 1,
                        lease_expires_at=expires)

    def finish_work(self, run_id: str, key: str, state: WorkState,
                    error_category: ErrorCategory | None = None) -> None:
        if state == WorkState.RUNNING:
            raise _error('state', 'invalid_value', 'use claim_work to run an item')
        with self._write() as db:
            changed = db.execute(
                'UPDATE work SET state = ?, lease_expires_at = NULL, error_category = ? '
                'WHERE run_id = ? AND key = ?',
                (state.value, error_category and error_category.value, run_id, key)).rowcount
            if not changed:
                raise _error('key', 'unknown_reference', f'run {run_id} has no work item {key}')

    def list_work(self, run_id: str) -> tuple[WorkItem, ...]:
        rows = self._all(f'SELECT {_WORK_COLUMNS} FROM work WHERE run_id = ? ORDER BY seq', (run_id,))
        return tuple(WorkItem(run_id=r[0], key=r[1], state=r[2], attempts=r[3], lease_expires_at=r[4],
                              error_category=r[5]) for r in rows)

    # --- Cached replay ----------------------------------------------------

    def put_replay(self, result: EvidenceResult) -> None:
        if result.status not in (WorkState.SUCCEEDED, WorkState.INVALID):
            raise _error('status', 'invalid_value', 'only succeeded and invalid results are replayable')
        with self._write() as db:
            db.execute('INSERT OR REPLACE INTO replays VALUES (?, ?)', (result.replay_key, result.to_json()))

    def get_replay(self, key: str) -> EvidenceResult:
        row = self._one('SELECT body FROM replays WHERE replay_key = ?', (key,))
        if row is None:
            raise ReplayMissError(f'no stored result for {key}')
        return EvidenceResult.from_json(row[0])
