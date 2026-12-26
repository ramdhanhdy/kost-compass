"""Entity matching baseline: candidate pairs, rule suggestions and reversible decisions.

Rules only suggest. A merge or split is a reviewer's edge, stored with
``Store.add_edge`` and read back with ``Store.list_edges(include_superseded=True)``.
"""

from .candidates import ResolutionRecord, build_records, candidate_pairs, pair_features
from .history import Conflict, Grouping, current_edges, group, merge, revert, split
from .rules import MODEL_VERSION, classify, suggest_edges

__all__ = [
    'Conflict', 'Grouping', 'MODEL_VERSION', 'ResolutionRecord', 'build_records', 'candidate_pairs',
    'classify', 'current_edges', 'group', 'merge', 'pair_features', 'revert', 'split', 'suggest_edges',
]
