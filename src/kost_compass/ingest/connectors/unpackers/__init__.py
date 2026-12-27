"""Source-aware unpackers dispatching via ``SOURCE_REGISTRY`` extraction strategies."""

from __future__ import annotations

from ..protocol import SourceUnpacker
from ..registry import get_source_spec
from .hydration import HydrationJsonUnpacker
from .json_ld import (
    InfokostCollector,
    JsonLdDomUnpacker,
    PinhomeCollector,
    extract_infokost_primary_links,
    filter_pinhome_rental_urls,
)
from .scoped_dom import ScopedDomUnpacker


def unpacker_for(source_id: str) -> SourceUnpacker:
    """Return the configured ``SourceUnpacker`` for ``source_id`` via ``SOURCE_REGISTRY``."""
    spec = get_source_spec(source_id)
    if spec.extraction_strategy == 'hydration_json':
        return HydrationJsonUnpacker(spec.source_id)
    if spec.extraction_strategy == 'json_ld_dom':
        return JsonLdDomUnpacker(spec.source_id)
    if spec.extraction_strategy == 'scoped_dom':
        return ScopedDomUnpacker(spec.source_id)
    raise ValueError(f'unsupported extraction strategy: {spec.extraction_strategy!r}')


__all__ = [
    'HydrationJsonUnpacker',
    'InfokostCollector',
    'JsonLdDomUnpacker',
    'PinhomeCollector',
    'ScopedDomUnpacker',
    'extract_infokost_primary_links',
    'filter_pinhome_rental_urls',
    'unpacker_for',
]
