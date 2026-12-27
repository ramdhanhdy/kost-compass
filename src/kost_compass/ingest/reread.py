"""Read every stored page again after the site readers change. No site is asked for anything."""

from __future__ import annotations

import json
from typing import Any

from ..warehouse.blobs import BlobStore
from ..warehouse.schema import CAPTURE_SOURCES, resolve_capture_table
from .connector import SchemaDrift
from .connectors.unpackers import unpacker_for


def reread_captures(conn: Any, blobs: BlobStore) -> dict[str, dict[str, int]]:
    counts = {}
    for source_id in CAPTURE_SOURCES:
        table, unpacker = resolve_capture_table(source_id), unpacker_for(source_id)
        pages = conn.execute(
            f'SELECT capture_id, blob_uri, source_url, payload_format, extracted_json -> \'discovery_context\' FROM {table}'
            ' WHERE unpacker_version <> %s', (unpacker.unpacker_version,)).fetchall()
        done = failed = 0
        for capture_id, blob_uri, url, payload_format, context in pages:
            try:
                page = unpacker.unpack(blobs.get_bytes(blob_uri), url=url, payload_format=payload_format,
                                       discovery_context=context)
            except SchemaDrift:  # keep the older reading
                failed += 1
                continue
            conn.execute(
                f'UPDATE {table} SET extracted_json = %s::jsonb, unpacker_version = %s, has_structured_price_box = %s,'
                ' has_coordinate_tokens = %s, parse_warnings = %s::text[] WHERE capture_id = %s',
                (json.dumps(page.extracted_json), page.unpacker_version, page.has_structured_price_box,
                 page.has_coordinate_tokens, list(page.parse_warnings), capture_id))
            done += 1
        counts[source_id] = {'reread': done, 'failed': failed}
    conn.commit()
    return counts
