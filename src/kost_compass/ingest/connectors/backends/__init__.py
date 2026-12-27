"""Pluggable web acquisition backends (self-hosted HTTP and external search/scrape APIs)."""

from .api_backends import (
    ApiHttpResponse,
    ExaAcquisitionBackend,
    HttpSend,
    ParallelAcquisitionBackend,
    ScaleDownAcquisitionBackend,
)
from .custom_http import CustomHttpBackend

__all__ = [
    'ApiHttpResponse',
    'CustomHttpBackend',
    'ExaAcquisitionBackend',
    'HttpSend',
    'ParallelAcquisitionBackend',
    'ScaleDownAcquisitionBackend',
]
