"""Evidence providers. Call them through ``kost_compass.evidence.pipeline.run_task`` or ``EvidenceRouter``."""

from .base import Answer, BaseProvider, Failure
from .general import GeneralModelProvider
from .model import RemoteProvider, Reply
from .replay import ReplayProvider
from .rules import RulesProvider, template_summary
from .scaledown import ScaleDownProvider, Wire, scaledown_wire
from .search_extract import ExaExtractProvider, ParallelExtractProvider

__all__ = [
    'Answer',
    'BaseProvider',
    'ExaExtractProvider',
    'Failure',
    'GeneralModelProvider',
    'ParallelExtractProvider',
    'RemoteProvider',
    'ReplayProvider',
    'Reply',
    'RulesProvider',
    'ScaleDownProvider',
    'Wire',
    'scaledown_wire',
    'template_summary',
]
