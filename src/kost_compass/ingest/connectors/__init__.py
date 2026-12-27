"""Pluggable acquisition backends, source unpackers, and bounded connectors."""

from .adapters import (
    ADAPTER_VERSION,
    REQUIRED_KEYS,
    SOURCE_CONFIGS,
    GenericHtmlConnector,
    SourceConfig,
    adapter_for,
    parse_html_capture,
    parse_html_listing,
)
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
from .unpackers import (
    HydrationJsonUnpacker,
    InfokostCollector,
    JsonLdDomUnpacker,
    PinhomeCollector,
    ScopedDomUnpacker,
    unpacker_for,
)

__all__ = [
    'ADAPTER_VERSION',
    'AcquiredPayload',
    'AcquisitionBackend',
    'ArtifactRole',
    'CustomHttpBackend',
    'DEFAULT_USER_AGENT',
    'DiscoveredRef',
    'DiscoveryBatch',
    'ExtractionStrategyName',
    'ExaAcquisitionBackend',
    'GenericHtmlConnector',
    'HtmlDocument',
    'HydrationJsonUnpacker',
    'InfokostCollector',
    'JsonLdDomUnpacker',
    'ParallelAcquisitionBackend',
    'PayloadFormat',
    'PinhomeCollector',
    'REQUIRED_KEYS',
    'RegistrySourceCollector',
    'RequestsTransport',
    'SOURCE_CONFIGS',
    'SOURCE_REGISTRY',
    'ScaleDownAcquisitionBackend',
    'ScopedDomUnpacker',
    'SourceCollector',
    'SourceConfig',
    'SourceSpec',
    'SourceUnpacker',
    'UnpackedCapture',
    'adapter_for',
    'collect_and_unpack_batch',
    'get_source_spec',
    'parse_html',
    'parse_html_capture',
    'parse_html_listing',
    'unpacker_for',
]
