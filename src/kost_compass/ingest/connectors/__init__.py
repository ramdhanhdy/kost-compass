"""Pluggable acquisition backends, source unpackers, and bounded connectors."""

from .backends import (
    CustomHttpBackend,
    ExaAcquisitionBackend,
    ParallelAcquisitionBackend,
    ScaleDownAcquisitionBackend,
)
from .html import HtmlDocument, parse_html
from .http import DEFAULT_USER_AGENT, RequestsTransport
from .protocol import (
    AcquiredPayload,
    AcquisitionBackend,
    ArtifactRole,
    DiscoveredRef,
    DiscoveryBatch,
    ExtractionStrategyName,
    PayloadFormat,
    RegistrySourceCollector,
    SourceCollector,
    SourceUnpacker,
    UnpackedCapture,
    collect_and_unpack_batch,
)
from .registry import SOURCE_REGISTRY, SourceSpec, get_source_spec
from .unpackers import SiteUnpacker, unpacker_for

__all__ = [
    'AcquiredPayload',
    'AcquisitionBackend',
    'ArtifactRole',
    'CustomHttpBackend',
    'DEFAULT_USER_AGENT',
    'DiscoveredRef',
    'DiscoveryBatch',
    'ExtractionStrategyName',
    'ExaAcquisitionBackend',
    'HtmlDocument',
    'ParallelAcquisitionBackend',
    'PayloadFormat',
    'RegistrySourceCollector',
    'RequestsTransport',
    'SOURCE_REGISTRY',
    'ScaleDownAcquisitionBackend',
    'SiteUnpacker',
    'SourceCollector',
    'SourceSpec',
    'SourceUnpacker',
    'UnpackedCapture',
    'collect_and_unpack_batch',
    'get_source_spec',
    'parse_html',
    'unpacker_for',
]
