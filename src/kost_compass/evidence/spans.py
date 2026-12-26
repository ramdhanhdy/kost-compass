"""Evidence records, text boundaries and room scoping.

Offsets are zero-based, half-open Unicode code point offsets into the exact
input text, so ``text[start:end] == quote`` always holds.
"""

import re
from dataclasses import dataclass

STATED = 'stated'
UNKNOWN = 'unknown'
CONFLICTING = 'conflicting'


@dataclass(frozen=True, slots=True)
class Finding:
    """One claim read from the text. ``value`` is None when it cannot be told.

    ``field`` and the meaning of ``value``:

    ==================  ==========================================================
    price               rupiah int; see ``kind``, ``period``, ``promo_months``
    other_charge        rupiah int for a named extra (``label``), never rent
    deposit             rupiah int; ``multiple`` of rent, ``basis``, ``refundable``
    payment_terms       ``'upfront'``
    electricity, water  ``'included'``, ``'separate'`` or ``'capped'``
    bathroom            ``'inside'``, ``'outside'`` or ``'shared'``
    vacancy             ``'full'`` or ``'available'``; advertised, never verified
    waitlist            ``'offered'``; not a vacancy
    distance_claim      marketing number in ``unit``; never a verified route
    ==================  ==========================================================
    """

    field: str
    value: int | str | None
    start: int
    end: int
    quote: str
    status: str
    room: str | None = None
    when: str | None = None
    kind: str | None = None  # rent, regular, promo, lower_bound, approximate, range
    period: str | None = None  # month, year, week, day, multi_month
    period_months: int | None = None
    promo_months: int | None = None
    multiple: int | None = None
    basis: tuple[int, int] | None = None
    refundable: bool | None = None
    cap_kwh: int | None = None
    cap_idr: int | None = None
    label: str | None = None
    unit: str | None = None  # minutes, meters
    mode: str | None = None  # walk, motorcycle, car; only when the text says so


def finding(text: str, field: str, value, start: int, end: int, **extra) -> Finding:
    status = UNKNOWN if value is None else STATED
    return Finding(field, value, start, end, text[start:end], status, **extra)


# A dot inside a number, after "Rp" or in "K.M" does not end a sentence.
_SENTENCE = re.compile(r'[;!?·•|]|\n[ \t\r]*\n|(?<!\brp)(?<!\bk)(?<!\bk\.m)\.(?!\d)', re.I)
_CLAUSE = re.compile(_SENTENCE.pattern + r'|,(?!\d)|(?<!\d),', re.I)


def _bounds(boundary: re.Pattern, text: str, start: int, end: int) -> tuple[int, int]:
    left = 0
    for match in boundary.finditer(text, 0, start):
        left = match.end()
    right = boundary.search(text, end)
    return left, right.start() if right else len(text)


def sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    return _bounds(_SENTENCE, text, start, end)


def clause_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    return _bounds(_CLAUSE, text, start, end)


def is_question(text: str, end: int) -> bool:
    match = _SENTENCE.search(text, end)
    return bool(match) and match.group() == '?'


_ROOM = r'(?:deluxe|delux|dlx|reguler|regular|standard|standar|premium|superior|vip|suite|ekonomi|(?:tipe|type)[ \t]+[a-d])\b'
_ROOM_RE = re.compile(r'\b(' + _ROOM + ')', re.I)
_FOR_ROOM = re.compile(
    r'\s*(?:\(\s*|(?:untuk|utk|khusus|di)\s+)(?:(?:tipe|kamar)\s+)?(' + _ROOM + ')', re.I)
_NEXT_ROOM = re.compile(r'[ \t]+(?:(?:tipe|type|kamar)[ \t]+)?(' + _ROOM + ')', re.I)
_FOR_BEFORE = re.compile(r'(?:\(|\b(?:untuk|utk|khusus|di))\s*(?:(?:tipe|kamar)\s+)?$', re.I)
_ALIASES = {'delux': 'deluxe', 'dlx': 'deluxe', 'regular': 'reguler', 'standard': 'standar'}


def _canonical(label: str) -> str:
    label = ' '.join(label.lower().split()).replace('type ', 'tipe ')
    return _ALIASES.get(label, label)


def _preceding_room(text: str, left: int, start: int) -> str | None:
    label = None
    for match in _ROOM_RE.finditer(text, left, start):
        # "... untuk deluxe" belongs to the claim before it, not the one after.
        if not _FOR_BEFORE.search(text, max(left, match.start() - 24), match.start()):
            label = match.group(1)
    return label


def room_scope(text: str, start: int, end: int) -> str | None:
    """Room type a claim at ``text[start:end]`` is limited to, or None."""
    match = _FOR_ROOM.match(text, end)
    if match:
        return _canonical(match.group(1))
    inner = _ROOM_RE.search(text, start, end)
    if inner:
        return _canonical(inner.group(1))
    label = _preceding_room(text, clause_bounds(text, start, end)[0], start)
    if label is None:
        match = _NEXT_ROOM.match(text, end)
        label = match.group(1) if match else _preceding_room(
            text, sentence_bounds(text, start, end)[0], start)
    return _canonical(label) if label else None
