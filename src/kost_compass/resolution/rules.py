"""Deterministic rule baseline. It suggests a relationship and never merges.

Price is recorded as a feature and decides nothing. A shared brand, building or
map point never makes two rooms the same. The rules give no probability, so
``score`` stays null.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from ..contracts import OfferBundle, Relationship, ResolutionDecision, ResolutionEdge
from .candidates import build_records, candidate_pairs, pair_features
from .history import current_edges, new_edge

MODEL_VERSION = 'rules-1'
NEAR_M = 40.0  # same building, after allowing for stated uncertainty
FAR_M = 150.0  # different sites, after allowing for stated uncertainty


def classify(features: dict) -> tuple[Relationship, str]:
    """The relationship the features support, and why."""
    distance = features.get('distance_m')
    slack = features.get('location_uncertainty_m', 0.0)
    far = distance is not None and distance - slack > FAR_M
    near = distance is not None and distance + slack <= NEAR_M
    similarity = features.get('name_similarity')
    names_match = similarity == 1.0
    names_clash = similarity == 0.0 or features.get('name_numbers_differ', False)

    if features['same_source_key']:
        if far or names_clash or features.get('same_room_label') is False:
            return (Relationship.INSUFFICIENT_EVIDENCE,
                    'the source key is the same but the place or room differs; the key may be reused')
        return Relationship.SAME_OFFER, 'same source and source offer key'

    known_property = features.get('same_property_id', False) or features.get('same_room_type_id', False)
    linked = known_property or features.get('same_url', False) or (names_match and near)
    if linked and (far or names_clash):
        return Relationship.INSUFFICIENT_EVIDENCE, 'identifiers or names disagree with other evidence'
    if linked:
        if features.get('same_room_label') and not features.get('facility_conflicts') \
                and features.get('same_capacity') is not False:
            return Relationship.SAME_ROOM_TYPE, 'same property and same room label'
        return Relationship.SAME_PROPERTY, 'same property; the room is different or not established'
    if far:
        return Relationship.DISTINCT, 'locations are too far apart to be one building'
    if distance is None and similarity is not None and not names_match and features.get('same_area') is False:
        return Relationship.DISTINCT, 'different names in different areas'
    if names_match:
        return Relationship.INSUFFICIENT_EVIDENCE, 'same name without a location that shows the same site'
    return Relationship.INSUFFICIENT_EVIDENCE, 'not enough shared evidence'


def suggest_edges(bundles: Iterable[OfferBundle], *, now: datetime,
                  history: Sequence[ResolutionEdge] = ()) -> tuple[ResolutionEdge, ...]:
    """New rule edges for the candidate pairs. Append them with ``Store.add_edge``.

    ``history`` is what is already recorded. A pair a reviewer decided is left alone,
    and an unchanged suggestion is not repeated.
    """
    records = build_records(bundles)
    current = current_edges(history)
    edges = []
    for (left, right), blocks in candidate_pairs(records).items():
        previous = current.get((left, right))
        if previous is not None and previous.reviewer is not None:
            continue
        features = pair_features(records[left], records[right])
        relationship, rationale = classify(features)
        features['blocks'] = ','.join(blocks)
        if previous is not None and (previous.relationship, previous.features) == (relationship, features):
            continue
        decision = (ResolutionDecision.KEEP_SEPARATE if relationship == Relationship.DISTINCT
                    else ResolutionDecision.DEFER)
        edges.append(new_edge(left, right, relationship=relationship, decision=decision, features=features,
                              rationale=rationale, model_version=MODEL_VERSION, now=now, previous=previous))
    return tuple(edges)
