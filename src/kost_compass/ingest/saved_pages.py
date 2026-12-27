"""Load pages already on disk, so a run can be repeated without asking a site again."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from ..warehouse.blobs import BlobStore
from .connector import SchemaDrift
from .connectors.protocol import AcquiredPayload, capture_row
from .connectors.unpackers import unpacker_for


def saved_captures(folder: Path, source_id: str, blob_store: BlobStore, *, run_id: str
                   ) -> Iterator[tuple[Path, dict[str, Any] | str]]:
    """Each page with its capture row, or the reason it could not be read.

    ``folder`` holds ``<name>.json`` with ``url`` and ``observed_at`` beside the page as
    ``<name>.html``, or ``<name>.txt`` for the visible text of a rendered page.
    """
    unpacker = unpacker_for(source_id)
    for seq, sidecar in enumerate(sorted(folder.glob('*.json')), 1):
        meta = json.loads(sidecar.read_text(encoding='utf-8'))
        rendered = sidecar.with_suffix('.txt')
        page = rendered if rendered.exists() else sidecar.with_suffix('.html')
        if not page.exists():
            yield sidecar, 'page file missing'
            continue
        payload = AcquiredPayload(
            url=meta['url'], status=200, body=page.read_bytes(), elapsed_ms=0,
            payload_format='rendered_dom' if page == rendered else 'raw_html',
            acquisition_provider='saved_page', acquisition_version='1')
        try:
            yield page, capture_row(payload, blob_store, unpacker, source_id=source_id, run_id=run_id, seq=seq,
                                    fetched_at=datetime.fromisoformat(meta['observed_at']))
        except SchemaDrift as error:
            yield page, str(error)
