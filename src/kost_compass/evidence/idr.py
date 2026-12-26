"""Indonesian rupiah notation to integer rupiah. Ambiguous notation gives None."""

import re
from decimal import Decimal

NUMBER = r'\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d{1,3}(?:,\d{3}){2,}|\d+(?:[.,]\d+)?'
SUFFIX = r'(?:juta|jt|ribu|rb|k)\b'

MONEY = re.compile(
    r'(?<![\w.,])(?:(?P<currency>(?:rp|idr)\b\.?|rp(?=\d)|rp\.(?=\d))\s*)?'
    r'(?<!\d[.,])(?P<number>' + NUMBER + r')(?![.,]?\d)'
    r'(?:[ \t\r\n]*(?P<suffix>' + SUFFIX + r'))?', re.I)

_DOTTED = re.compile(r'\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?')
_COMMA_GROUPED = re.compile(r'\d{1,3}(?:,\d{3}){2,}')


def is_grouped(number: str) -> bool:
    return bool(_DOTTED.fullmatch(number) or _COMMA_GROUPED.fullmatch(number))


def amount_idr(number: str, suffix: str | None = None, currency: bool = False) -> int | None:
    """Normalize one written number.

    ``1,8``/``1.8`` with ``jt`` is 1,800,000 (decimal only under an explicit
    abbreviation). Without a suffix a grouped number is taken literally, except
    that a small one such as ``2.500`` (thousands? millions?) stays None unless
    "Rp" says it is literal.
    """
    suffix = (suffix or '').lower()
    if suffix:
        if _DOTTED.fullmatch(number):
            # "1.800rb" is grouped thousands; "1.800jt" could be 1.8 or 1800.
            if suffix in ('jt', 'juta'):
                return None
            value = Decimal(number.replace('.', '').replace(',', '.'))
        elif re.fullmatch(r'\d+(?:[.,]\d{1,2})?', number):
            value = Decimal(number.replace(',', '.'))
        else:
            return None
        value *= 1_000_000 if suffix in ('jt', 'juta') else 1_000
    elif is_grouped(number):
        if _COMMA_GROUPED.fullmatch(number):
            value = Decimal(number.replace(',', ''))
        else:
            value = Decimal(number.replace('.', '').replace(',', '.'))
        if value < 10_000 and not currency:
            return None
    elif number.isdigit():
        value = Decimal(number)
        if value < 10_000 and not currency:
            return None
    else:
        return None
    return int(value) if value == int(value) else None
