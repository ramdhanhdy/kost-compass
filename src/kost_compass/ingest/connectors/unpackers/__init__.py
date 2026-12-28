"""Turn a stored page into the warehouse's raw room records. No network, no clock."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ...redact import redact
from ..protocol import PayloadFormat, UnpackedCapture
from ..registry import get_source_spec
from .sites import BUILDING_KEYS, READERS, ROOM_KEYS, shared_photo

_HEADING = re.compile(r'^\s*#\s+(.+)$', re.M)
_NUMBER = re.compile(r'-?\d+(?:\.\d+)?')


@dataclass(frozen=True, slots=True)
class SiteUnpacker:
    source_id: str
    unpacker_version: str = 'sites-21'

    def unpack(self, payload: bytes, *, url: str, payload_format: PayloadFormat = 'raw_html',
               discovery_context: dict[str, Any] | None = None) -> UnpackedCapture:
        """Raises ``SchemaDrift`` when the page lacks the data block the site is known to carry."""
        page = payload.decode('utf-8', errors='replace')
        structured = payload_format in ('raw_html', 'rendered_dom')
        data = READERS[self.source_id](page, url) if structured else _text_only(page, url)
        building, rooms = data['building'], data['rooms']
        for room in rooms:  # sites that tick facilities per room; the others say it in their own field
            room.setdefault('bath_raw', 'yes' if 'bath' in (room.get('details') or {}).get('has', {}) else None)
        building['photo_url'] = shared_photo(page) if structured else None
        days = [day for day in (building['changed_on'], (discovery_context or {}).get('changed_on')) if day]
        building['changed_on'] = max(days, default=None)
        warnings = list(data.get('warnings', ()))
        has_price = any(room['price_raw'] for room in rooms)
        tokens = (building['lat_token'], building['lon_token'])
        if not rooms:
            warnings.append('no_rooms')
        if not has_price:
            warnings.append('missing_structured_price_box')
        if None in tokens:
            warnings.append('missing_coordinate_tokens')
        elif not all(_NUMBER.fullmatch(token) for token in tokens):
            warnings.append('malformed_coordinate_token')
        return UnpackedCapture(
            unpacker_name='site_reader' if structured else 'text_only', unpacker_version=self.unpacker_version,
            extraction_strategy=(get_source_spec(self.source_id).extraction_strategy
                                 if structured else 'provider_structured'),
            extracted_json={'building': building, 'rooms': rooms, 'discovery_context': discovery_context},
            has_structured_price_box=has_price, has_coordinate_tokens=None not in tokens,
            parse_warnings=tuple(warnings))


def _text_only(page: str, url: str) -> dict[str, Any]:
    """A search provider's markdown or JSON: the site's own price box and pin did not survive it."""
    heading = _HEADING.search(page)
    text = redact(page).text
    return {'building': dict.fromkeys(BUILDING_KEYS) | {'key': url, 'title': heading and redact(heading[1]).text},
            'rooms': [dict.fromkeys(ROOM_KEYS) | {'key': url, 'url': url, 'text': text}],
            'warnings': ['structured_data_lost']}


def unpacker_for(source_id: str) -> SiteUnpacker:
    get_source_spec(source_id)
    if source_id not in READERS:
        raise ValueError(f'no unpacker for {source_id!r}')
    return SiteUnpacker(source_id)


__all__ = ['SiteUnpacker', 'unpacker_for']
