"""Evidence providers. Call them through ``kost_compass.evidence.pipeline.run_task``."""

from .base import Answer, BaseProvider, Failure
from .general import GeneralModelProvider
from .jev_typed import JevProvider
from .model import RemoteProvider, Reply
from .replay import ReplayProvider
from .rules import RulesProvider, template_summary
from .scaledown import ScaleDownProvider, Wire

__all__ = ['Answer', 'BaseProvider', 'Failure', 'GeneralModelProvider', 'JevProvider',
           'RemoteProvider', 'ReplayProvider', 'Reply', 'RulesProvider', 'ScaleDownProvider',
           'Wire', 'template_summary']
