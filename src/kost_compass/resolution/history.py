"""Reviewer decisions and grouping over an append-only edge history.

Every change is a new edge that supersedes the previous one for the pair, so a
merge or split can always be undone. Grouping reads edges and never edits offers.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from ..contracts import (
    ContractError, FieldError, Relationship, ResolutionDecision, ResolutionEdge, canonical_json, text_digest,
)

REVIEW_VERSION = 'review'

# How much two records share. A higher level implies every lower one.
_LEVEL = {
    Relationship.INSUFFICIENT_EVIDENCE: 0,
    Relationship.DISTINCT: 0,
    Relationship.SAME_PROPERTY: 1,
    Relationship.SAME_ROOM_TYPE: 2,
    Relationship.SAME_OFFER: 3,
}


def _error(path: str, code: str, message: str) -> ContractError:
    return ContractError([FieldError(path, code, message)])


def _pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left < right else (right, left)


def current_edges(history: Sequence[ResolutionEdge]) -> dict[tuple[str, str], ResolutionEdge]:
    """The edge in force for each pair. ``history`` is in the order it was recorded."""
    superseded = {edge.supersedes for edge in history}
    return {(edge.left_observation_id, edge.right_observation_id): edge
            for edge in history if edge.edge_id not in superseded}


def new_edge(left: str, right: str, *, relationship: Relationship, decision: ResolutionDecision,
             features: dict, rationale: str, model_version: str, now: datetime,
             previous: ResolutionEdge | None = None, reviewer: str | None = None) -> ResolutionEdge:
    """An edge whose ID follows from its content, so writing it twice is harmless."""
    left, right = _pair(left, right)
    supersedes = previous.edge_id if previous else None
    identity = canonical_json([left, right, relationship, decision, features, rationale, model_version,
                               now.isoformat(), reviewer, supersedes])
    return ResolutionEdge(
        edge_id='edge-' + text_digest(identity)[7:31], left_observation_id=left, right_observation_id=right,
        features=features, score=None, relationship=relationship, decision=decision, rationale=rationale,
        model_version=model_version, decided_at=now, reviewer=reviewer, supersedes=supersedes)


def _reviewed(left: str, right: str, previous: ResolutionEdge | None, relationship: Relationship,
              decision: ResolutionDecision, reviewer: str, rationale: str, now: datetime) -> ResolutionEdge:
    if not reviewer or not reviewer.strip():
        raise _error('reviewer', 'required', 'a manual decision names its reviewer')
    return new_edge(left, right, relationship=relationship, decision=decision,
                    features=previous.features if previous else {}, rationale=rationale,
                    model_version=REVIEW_VERSION, now=now, previous=previous, reviewer=reviewer)


def merge(history: Sequence[ResolutionEdge], left: str, right: str, relationship: Relationship, *,
          reviewer: str, rationale: str, now: datetime) -> ResolutionEdge:
    """A reviewer's decision that two observations share ``relationship``."""
    previous = current_edges(history).get(_pair(left, right))
    return _reviewed(left, right, previous, relationship, ResolutionDecision.MERGE, reviewer, rationale, now)


def split(history: Sequence[ResolutionEdge], left: str, right: str, *,
          relationship: Relationship = Relationship.DISTINCT,
          reviewer: str, rationale: str, now: datetime) -> ResolutionEdge:
    """Take a merged pair apart. ``relationship`` is what the two still share.

    A split also holds against indirect links: other merges cannot rejoin the pair.
    """
    previous = current_edges(history).get(_pair(left, right))
    if previous is None or previous.decision != ResolutionDecision.MERGE:
        raise _error('decision', 'status_mismatch', 'only a merged pair can be split')
    if _LEVEL[relationship] >= _LEVEL[previous.relationship]:
        raise _error('relationship', 'invalid_value', f'must share less than {previous.relationship}')
    return _reviewed(left, right, previous, relationship, ResolutionDecision.SPLIT, reviewer, rationale, now)


def revert(history: Sequence[ResolutionEdge], left: str, right: str, *,
           reviewer: str, rationale: str, now: datetime) -> ResolutionEdge:
    """Undo the latest decision for a pair by restoring the one before it.

    ``history`` must include superseded edges. Undoing a first decision leaves the
    pair deferred.
    """
    current = current_edges(history).get(_pair(left, right))
    if current is None:
        raise _error('edge_id', 'unknown_reference', 'the pair has no decision to undo')
    relationship, decision = Relationship.INSUFFICIENT_EVIDENCE, ResolutionDecision.DEFER
    if current.supersedes is not None:
        before = next((e for e in history if e.edge_id == current.supersedes), None)
        if before is None:
            raise _error('supersedes', 'unknown_reference', 'history must include superseded edges')
        relationship, decision = before.relationship, before.decision
    return _reviewed(left, right, current, relationship, decision, reviewer, rationale, now)


@dataclass(frozen=True, slots=True)
class Conflict:
    """Merges that join a pair another edge keeps apart. None of ``members`` is grouped."""

    members: tuple[str, ...]
    apart: tuple[tuple[str, str], ...]
    edge_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Grouping:
    groups: tuple[tuple[str, ...], ...]  # every observation exactly once
    conflicts: tuple[Conflict, ...]


def _keeps_apart(edge: ResolutionEdge, level: int) -> bool:
    if edge.decision == ResolutionDecision.MERGE:
        return False
    # An undecided "not enough evidence" constrains nothing; a split always does.
    if (edge.decision != ResolutionDecision.SPLIT
            and edge.relationship == Relationship.INSUFFICIENT_EVIDENCE):
        return False
    return _LEVEL[edge.relationship] < level


def group(observation_ids: Iterable[str], history: Sequence[ResolutionEdge],
          level: Relationship) -> Grouping:
    """Cluster observations at ``level`` using merge edges only.

    A cluster that would join a pair kept apart is a contradiction. It is reported
    and left as single observations, so no merge wins by arriving first.
    """
    wanted = _LEVEL[level]
    if not wanted:
        raise _error('level', 'invalid_value', f'cannot group by {level}')
    parent = {key: key for key in observation_ids}

    def root(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    edges = [edge for (left, right), edge in current_edges(history).items()
             if left in parent and right in parent]
    merges = [e for e in edges
              if e.decision == ResolutionDecision.MERGE and _LEVEL[e.relationship] >= wanted]
    for edge in merges:
        parent[root(edge.left_observation_id)] = root(edge.right_observation_id)

    clashes: dict[str, list[ResolutionEdge]] = {}
    for edge in edges:
        if _keeps_apart(edge, wanted) and root(edge.left_observation_id) == root(edge.right_observation_id):
            clashes.setdefault(root(edge.left_observation_id), []).append(edge)

    clusters: dict[str, list[str]] = {}
    for key in sorted(parent):
        clusters.setdefault(root(key), []).append(key)

    groups: list[tuple[str, ...]] = []
    conflicts = []
    for top, members in clusters.items():
        if top not in clashes:
            groups.append(tuple(members))
            continue
        groups.extend((member,) for member in members)
        involved = clashes[top] + [e for e in merges if root(e.left_observation_id) == top]
        conflicts.append(Conflict(
            members=tuple(members),
            apart=tuple(sorted((e.left_observation_id, e.right_observation_id) for e in clashes[top])),
            edge_ids=tuple(sorted(e.edge_id for e in involved))))
    return Grouping(groups=tuple(sorted(groups)), conflicts=tuple(sorted(conflicts, key=lambda c: c.members)))
