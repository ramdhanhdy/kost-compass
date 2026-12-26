"""Offline evaluation. One manifest rebuilds every table and chart; nothing here opens a connection."""

from .report import run_manifest

__all__ = ['run_manifest']
