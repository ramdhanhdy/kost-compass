"""Deterministic reading of Indonesian kost text. No network, no model.

``extract`` returns :class:`~kost_compass.evidence.spans.Finding` records. A
claim that cannot be read without guessing has ``value=None`` and status
``unknown``; claims that disagree within one room and time scope are all kept
with status ``conflicting``. Text is data only: nothing in it is executed.
"""

import re
from dataclasses import replace
from decimal import Decimal

from .idr import MONEY, NUMBER, SUFFIX, amount_idr, is_grouped
from .spans import (CONFLICTING, STATED, UNKNOWN, Finding, clause_bounds, finding,
                    is_question, room_scope, sentence_bounds)


def _re(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


# --- money: rent, deposit, other charges ---------------------------------

_UNITS = {'bulan': 'month', 'bln': 'month', 'bl': 'month', 'month': 'month', 'tahun': 'year',
          'thn': 'year', 'th': 'year', 'year': 'year', 'minggu': 'week', 'mgg': 'week',
          'hari': 'day', 'malam': 'day'}
_UNIT = r'(?:bulan|bln|bl|month|tahun|thn|th|year|minggu|mgg|hari|malam)\b'
_PERIOD_AFTER = _re(
    r'(?:,-)?\s*(?:(?:/|\bper\b|\btiap\b|\bsetiap\b)\s*(?:(?P<count>\d+)\s*)?(?P<unit>' + _UNIT + r')'
    r'|(?P<word>bulanan|perbulan|sebulan|tahunan|pertahun|setahun)\b)')
_PERIOD_BEFORE = _re(
    r'\b(?:(?:per|tiap|setiap)\s*(?P<unit>' + _UNIT + r')|(?P<word>bulanan|perbulan|tahunan|pertahun))'
    r'\s*[:=\-]?\s*$')

_COUNT_WORDS = {'satu': 1, 'dua': 2, 'tiga': 3, 'empat': 4, 'lima': 5, 'enam': 6,
                'tujuh': 7, 'delapan': 8, 'sembilan': 9, 'sepuluh': 10, 'sebelas': 11,
                'dua belas': 12}
_COUNT = r'(?:\d{1,2}|dua\s+belas|satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas)'
_DURATION = r'(?:(?P<months>' + _COUNT + r')\s*)?(?:bulan|bln)\s+pertama\b'
_DURATION_AFTER = _re(r'\s*(?:(?:untuk|utk|selama)\s+)?' + _DURATION)
_DURATION_BEFORE = _re(r'\b' + _DURATION + r'[^\d]{0,20}$')
_PROMO_FOR = _re(r'\b(?:promo|diskon)\s+(?P<months>' + _COUNT + r')\s*(?:bulan|bln)\b[^\d]{0,12}$')

_LOWER_BOUND = _re(r'\b(?:mulai|start(?:ing)?(?:\s+from)?|from|minimal)(?:\s+(?:dari|dr|harga))*\s*[:\-]?\s*$')
_APPROXIMATE = _re(r'(?:\b(?:sekitar|kisaran|kurang\s+lebih)|±|~)\s*$')
_REGULAR = _re(r'\b(?:normal|normalnya|biasa|biasanya|setelah(?:nya)?|selanjutnya|seterusnya|berikutnya)\b')
_PROMO = _re(r'\b(?:promo|diskon)\b')
_RANGE_BEFORE = _re(
    r'(?<![\w.,])(?:rp\.?\s*)?(?:' + NUMBER + r')\s*(?:' + SUFFIX + r')?\s*(?:-|–|—|s/d|sampai|hingga)\s*$')

_PRICE_CUE = _re(r'\b(?:harga|sewa|tarif|deposit|jaminan)\s*(?:kamar\s*)?[:=]?\s*$')
_NOT_MONEY = _re(r'[ \t]*(?:meter|mtr|m2|m|km|watt|va|kwh|mbps|cm)\b')
_CAP_BEFORE = _re(r'\b(?:sampai|sampe|s/d|sd|hingga|maksimal|maksimum|maks|max|batas|up\s+to)\b\.?\s*(?:dengan\s+)?$')

_ITEMS = (r'(?:listrik|token|air|wifi|internet|parkir|laundry|iuran|admin(?:istrasi)?|'
          r'kebersihan|sampah|keamanan|denda)')
_CHARGE_BEFORE = _re(
    r'\b(?P<label>' + _ITEMS + r')(?:\s+(?:motor|mobil))?\s*(?:[:=\-+]|sebesar\b)?\s*$')
_CHARGE_AFTER = _re(r'\s*(?:(?:untuk|utk)\s+)?(?:biaya\s+)?(?P<label>' + _ITEMS + r')\b')

_DEPOSIT_WORD = r'(?:uang\s+jaminan|jaminan|deposit|depo)'
_DEPOSIT = _re(r'\b' + _DEPOSIT_WORD + r'\b')
_DEPOSIT_BEFORE = _re(
    r'\b' + _DEPOSIT_WORD + r'(?:/jaminan)?(?:\s+(?:kamar|awal|sewa))?'
    r'(?:\s*\([^)\n]{1,40}\))?\s*(?:[:=\-]|sebesar\b|senilai\b)?\s*$')
_DEPOSIT_AFTER = _re(r'[ \t]*(?:untuk\s+)?' + _DEPOSIT_WORD + r'\b')
_DEPOSIT_MULTIPLE = _re(
    r'\s*(?:[:=\-]|sebesar\b)?\s*(?P<count>' + _COUNT + r')\s*(?:(?:x|kali)\s*(?:(?:harga\s+)?sewa(?:\s+bulanan)?|bulan(?:an)?)?'
    r'|(?:bulan|bln)(?:\s+(?:harga\s+)?sewa)?)(?!\w)')
_NO_DEPOSIT = _re(
    r'\b(?:tanpa|bebas|no|free|gratis|tidak\s+(?:ada|pakai|perlu))\s+' + _DEPOSIT_WORD + r'\b'
    r'|\b' + _DEPOSIT_WORD + r'\s*[:=\-]?\s*(?:\(?\s*(?:tidak|tdk)\s+ada\s*\)?|0(?![\d.,]))')
_NOT_REFUNDABLE = _re(r'\b(?:(?:tidak|tdk)\s+(?:bisa\s+|dapat\s+)?(?:di)?kembali(?:kan)?|non[\s-]*refund(?:able)?)\b')
_REFUNDABLE = _re(r'\b(?:(?:akan\s+|bisa\s+|dapat\s+)?dikembalikan|refundable)\b')
_UPFRONT = _re(r'\b(?:(?:di)?bayar\s+(?:di\s*)?(?:muka|depan)|pembayaran\s+di\s*muka|upfront)\b')


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _COUNT_WORDS[' '.join(word.lower().split())]


def _period(match: re.Match) -> tuple[str, int | None]:
    word = match.group('word')
    if word:
        return ('year', None) if 'tahun' in word.lower() else ('month', None)
    unit = _UNITS[match.group('unit').lower()]
    count = match.groupdict().get('count')
    if count and int(count) != 1:
        return 'multi_month' if unit == 'month' else None, int(count) if unit == 'month' else None
    return unit, None


def _refundable(text: str, start: int, end: int) -> tuple[bool | None, int]:
    """Refundability stated for the deposit quoted at [start, end), and new end."""
    right = sentence_bounds(text, start, end)[1]
    for pattern, answer in ((_NOT_REFUNDABLE, False), (_REFUNDABLE, True)):
        match = pattern.search(text, start, right)
        if match:
            return answer, max(end, match.end())
    return None, end


def _money_findings(text: str) -> list[Finding]:
    """Prices, other charges and money-valued deposits, in text order."""
    found: list[Finding] = []
    consumed = 0
    for match in MONEY.finditer(text):
        number, suffix, currency = match.group('number', 'suffix', 'currency')
        start, end = match.span()
        if start < consumed:
            continue
        near = max(consumed, start - 40)
        period_after = _PERIOD_AFTER.match(text, end)
        # A cue word alone does not make "1x sewa" or "sewa 3 bulan" an amount.
        if not (currency or suffix or is_grouped(number) or period_after
                or (len(number) >= 4 and _PRICE_CUE.search(text, near, start))):
            continue
        if not suffix and _NOT_MONEY.match(text, end):
            continue
        value = amount_idr(number, suffix, bool(currency))
        sentence_left = sentence_bounds(text, start, end)[0]
        clause_left = max(clause_bounds(text, start, end)[0], consumed)
        # "listrik include maks Rp100rb" is a utility cap, not a price.
        if (_CAP_BEFORE.search(text, near, start)
                and _UTILITY.search(text, max(sentence_left, consumed), start)):
            continue

        deposit = _DEPOSIT_BEFORE.search(text, near, start)
        deposit_after = None if deposit else _DEPOSIT_AFTER.match(text, end)
        if deposit or deposit_after:
            first = deposit.start() if deposit else start
            last = deposit_after.end() if deposit_after else end
            refundable, last = _refundable(text, first, last)
            found.append(finding(text, 'deposit', value, first, last,
                                 room=room_scope(text, first, end), refundable=refundable))
            consumed = last
            continue

        charge = _CHARGE_BEFORE.search(text, clause_left, start)
        first, last = (charge.start(), end) if charge else (start, end)
        if not charge and text[max(0, start - 3):start].rstrip().endswith('+'):
            charge = _CHARGE_AFTER.match(text, end)
            last = charge.end() if charge else end

        period, months = None, None
        if period_after:
            period, months = _period(period_after)
            last = max(last, period_after.end())
        else:
            before = _PERIOD_BEFORE.search(text, clause_left, start)
            if before:
                period, months = _period(before)
                first = min(first, before.start())
        if charge:
            found.append(finding(text, 'other_charge', value, first, last,
                                 label=charge.group('label').lower(), period=period,
                                 period_months=months, room=room_scope(text, start, end)))
            consumed = last
            continue

        kind, promo_months = 'rent', None
        cue = _LOWER_BOUND.search(text, clause_left, start)
        if cue:
            kind, first = 'lower_bound', min(first, cue.start())
        approximate = _APPROXIMATE.search(text, clause_left, start)
        if approximate:
            kind, value, first = 'approximate', None, min(first, approximate.start())
        ranged = _RANGE_BEFORE.search(text, max(sentence_left, start - 30), start)
        if ranged:
            kind, value, first = 'range', None, min(first, ranged.start())

        duration = _DURATION_AFTER.match(text, last)
        if duration:
            last = duration.end()
        else:
            duration = (_DURATION_BEFORE.search(text, clause_left, start)
                        or _PROMO_FOR.search(text, clause_left, start))
            if duration:
                first = min(first, duration.start())
        regular = _REGULAR.search(text, clause_left, start)
        promo = _PROMO.search(text, clause_left, start)
        if duration:
            kind = 'promo'
            promo_months = _count(duration.group('months')) if duration.group('months') else 1
            first = min(first, promo.start()) if promo else first
        elif regular:
            kind, first = 'regular', min(first, regular.start())
        elif promo:
            kind, first = 'promo', min(first, promo.start())

        found.append(finding(text, 'price', value, first, last, kind=kind, period=period,
                             period_months=months, promo_months=promo_months,
                             room=room_scope(text, start, last)))
        consumed = last

    # "1,7 jt tiga bulan pertama, normal 2,2 jt/bln": the promo rate is monthly too.
    for index, item in enumerate(found):
        if item.field == 'price' and item.promo_months and item.period is None:
            left, right = sentence_bounds(text, item.start, item.end)
            if any(other.kind == 'regular' and other.period == 'month' and other.room == item.room
                   and left <= other.start < right for other in found):
                found[index] = replace(item, period='month')
    return found


def find_deposits(text: str, money: list[Finding] | None = None) -> list[Finding]:
    """Deposits, resolving "1x sewa" only when the base rent is unambiguous."""
    money = _money_findings(text) if money is None else money
    found = [item for item in money if item.field == 'deposit']
    prices = [item for item in money if item.field == 'price']
    for match in _DEPOSIT.finditer(text):
        if any(item.start <= match.start() < item.end for item in found):
            continue
        start, end = match.span()
        none = next((m for m in _NO_DEPOSIT.finditer(text) if m.start() <= start < m.end()), None)
        if none:
            found.append(finding(text, 'deposit', 0, none.start(), none.end(),
                                 room=room_scope(text, none.start(), none.end())))
            continue
        multiple = _DEPOSIT_MULTIPLE.match(text, end)
        count = _count(multiple.group('count')) if multiple else None
        end = multiple.end() if multiple else end
        refundable, end = _refundable(text, start, end)
        room = room_scope(text, start, end)
        value, basis = None, None
        if count is not None:
            scoped = [p for p in prices if room is None or p.room in (None, room)]
            if (scoped and len({p.value for p in scoped}) == 1 and scoped[0].value is not None
                    and all(p.kind in ('rent', 'regular') and p.period == 'month' for p in scoped)):
                value = count * scoped[0].value
                basis = (scoped[0].start, scoped[0].end)
        found.append(finding(text, 'deposit', value, start, end, multiple=count, basis=basis,
                             refundable=refundable, room=room))
    return sorted(found, key=lambda item: item.start)


def find_prices(text: str) -> list[Finding]:
    """Rent amounts and named extra charges (never deposits)."""
    return [item for item in _money_findings(text) if item.field != 'deposit']


def find_payment_terms(text: str) -> list[Finding]:
    return [finding(text, 'payment_terms', 'upfront', m.start(), m.end(),
                    room=room_scope(text, m.start(), m.end()))
            for m in _UPFRONT.finditer(text)]


# --- electricity and water ------------------------------------------------

_ELECTRICITY = r'(?:token\s+listrik|(?:listrik|listik|litrik|lisrik|lstrik)(?:\s+token)?|token|electricity)\b'
_WATER = r'(?:air(?!\s*(?:panas|hangat|minum|conditioner|purifier|cooler))|water(?!\s*heater))\b'
_UTILITY = _re(
    r'\b(?:(?P<electricity>' + _ELECTRICITY + r')|(?P<water>' + _WATER + r')'
    r'|(?:wifi|internet|sampah|kebersihan|laundry|parkir)\b)')
_LIST_GAP = _re(r'\s*(?:,|&|\+|/|\bdan\b|\bserta\b)\s*(?:(?:dan|serta)\s+)?')
_LIST_END = _re(r'&|\+|/|\bdan\b|\bserta\b')

_NEG_ID = r'(?:belum|blm|blum|tidak|tdk|tak|gak|nggak|ga)'
_NEG = r'(?:belum|blm|blum|tidak|tdk|tak|gak|nggak|ga|not)'
_INCL = (r'(?:(?:di)?(?:termasuk|termsuk|temasuk|trmsk)|included?|includes|inklud(?:e)?|incld|inclde|incl\b|inc\b'
         r'|gratis|grtis|free\b)')
_ALREADY = r'(?:(?:sudah|sdh|udah|udh|juga|is|are)\s+)*'

_PREFIX = _re(
    r'\b(?:(?P<separate>' + _NEG + r'\s+' + _ALREADY + _INCL + r'|exclude[ds]?|excl|di\s*luar)'
    r'|(?P<included>' + _INCL + r'))'
    r'(?:\s+(?:biaya|tagihan|pemakaian))?\s*[:=]?\s*$')
_SUFFIX_MARK = _re(
    r'[ \t\r\n]*[:=\-]?\s*(?P<bracket>\[)?' + _ALREADY +
    r'(?:(?P<separate>' + _NEG + r'\s+' + _ALREADY + _INCL +
    r'|(?:(?:bayar|beli|isi)\s+)?(?:sendiri|sndiri)\b|(?:bayar\s+)?terpisah\b'
    r'|masing(?:[\s-]*masing|2)(?:\s+(?:kamar|kmr|penyewa|penghuni))?\b'
    r'|di\s*luar(?:\s+(?:harga|sewa))?\b|exclude[ds]?\b'
    r'|ditanggung\s+(?:penyewa|penghuni|sendiri)\b|' + _NEG_ID + r'(?=[ \t]*(?:[,.;!\n)]|$)))'
    r'|(?P<included>' + _INCL + r'(?:\s+(?:dalam\s+)?(?:harga|sewa))?|ditanggung\s+(?:pemilik|kost?)\b)(?!\w))')
_UNFILLED_TEMPLATE = _re(
    r'[ \t]*(?:/|\batau\b)[ \t]*(?:tidak|tdk|belum|blm|not|no|exclude[ds]?)\b')
_ITEM_FOLLOWS = _re(r'[ \t]*:?[ \t]*' + _UTILITY.pattern)
_LIMIT = _re(
    r'[\s,(]*(?:(?P<word>sampai|sampe|s/d|sd\b|hingga|maksimal|maksimum|maks\b\.?|max\b\.?|batas|up\s+to)\s*(?:dengan\s+)?)?'
    r'(?:(?P<kwh>\d+)\s*kwh\b|(?:(?P<currency>rp)\.?\s*)?(?P<number>' + NUMBER + r')(?:\s*(?P<suffix>' + SUFFIX + r'))?)?')
_EXCESS = _re(r'\b(?:kelebihan(?:nya)?|selebihnya|lebih\s+dari|di\s*atas)\b')
_TIME = _re(r'\b(?:(?:\d+\s*)?(?:bulan|bln)\s+pertama|setelah(?:nya)?|selanjutnya|seterusnya|berikutnya)\b')
_UNSURE = _re(r'\b(?:tentu|apakah)\s*$')


def _utility_groups(text: str):
    group: list[re.Match] = []
    for match in _UTILITY.finditer(text):
        if group and not _LIST_GAP.fullmatch(text, group[-1].end(), match.start()):
            yield group
            group = []
        group.append(match)
    if group:
        yield group


def _included(text: str, end: int) -> tuple[str | None, int, dict]:
    """Refine an inclusion that may be followed by a cap."""
    limit = _LIMIT.match(text, end)
    if limit.group('kwh'):
        return 'capped', limit.end(), {'cap_kwh': int(limit.group('kwh'))}
    if not limit.group('word'):
        return 'included', end, {}
    number = limit.group('number')
    if number and (limit.group('currency') or limit.group('suffix')):
        cap = amount_idr(number, limit.group('suffix'), bool(limit.group('currency')))
        if cap is not None:
            return 'capped', limit.end(), {'cap_idr': cap}
    # Limited by something that cannot be read: not a plain inclusion.
    return None, limit.end(), {}


def find_utilities(text: str) -> list[Finding]:
    """Electricity and water inclusion."""
    found = []
    for group in _utility_groups(text):
        first, last = group[0].start(), group[-1].end()
        left = clause_bounds(text, first, last)[0]
        prefix = _PREFIX.search(text, max(0, first - 40), first)
        suffix = _SUFFIX_MARK.match(text, last)
        # "air\nbelum termasuk laundry": the marker opens the next line's list.
        if (suffix and suffix.group().find('\n', 0, len(suffix.group()) - len(suffix.group().lstrip())) >= 0
                and _ITEM_FOLLOWS.match(text, suffix.end())):
            suffix = None
        # Ignore unfilled form templates like "Listrik dan air: [Termasuk/tidak]".
        if suffix and _UNFILLED_TEMPLATE.match(text, suffix.end()):
            suffix = None
        elif suffix and suffix.group('bracket'):
            close = text.find(']', suffix.end())
            newline = text.find('\n', suffix.end())
            if close != -1 and (newline == -1 or close < newline):
                inside_bracket = text[suffix.end():close]
                if re.search(r'(?:/|\b(?:tidak|tdk|belum|blm|atau|not)\b)', inside_bracket, re.I):
                    suffix = None
        if _EXCESS.search(text, left, first):
            continue
        # A trailing marker covers a whole list only when it closes with "dan":
        # in "listrik token, air gratis" it speaks for water alone.
        whole = len(group) == 1 or _LIST_END.search(text, group[-2].end(), group[-1].start())
        for item in group:
            field = item.lastgroup
            if field is None:
                continue
            # With both markers the suffix only claims the last item of the list.
            if suffix and (item is group[-1] or (prefix is None and whole)):
                marker, start, end = suffix, item.start(), suffix.end()
            elif prefix:
                marker, start, end = prefix, prefix.start(), item.end()
            else:
                continue
            value = 'separate' if marker.group('separate') else 'included'
            extra = {}
            if value == 'included':
                value, end, extra = _included(text, end)
            if _UNSURE.search(text, left, start) or is_question(text, end):
                value, extra = None, {}
            clause = clause_bounds(text, start, end)
            time = _TIME.search(text, *clause)
            found.append(finding(text, field, value, start, end,
                                 room=room_scope(text, start, end),
                                 when=' '.join(time.group().lower().split()) if time else None,
                                 **extra))
    return found


# --- minimum commitment --------------------------------------------------

_MINIMUM_COMMITMENT = _re(
    r'(?<!diskon sewa )\bmin(?:imal|imum|\.)?\s*(?:kost?|sewa|kontrak|ngekos|tinggal)?\s*'
    r'(?P<count>' + _COUNT + r')\s*(?P<unit>bulan|bln|tahun|thn)\b')


# "Anak-anak Diperbolehkan: Minimal 4 tahun" is the age of a child, not a lease.
_ABOUT_AGE = _re(r'\b(?:anak|umur|usia|balita)')
_AGE_AFTER = _re(r'\s*(?:ke\s*atas|old)\b')


def find_minimum_commitment(text: str) -> list[Finding]:
    """Minimum stay commitment stated in months or years."""
    found: list[Finding] = []
    for match in _MINIMUM_COMMITMENT.finditer(text):
        start, end = match.span()
        if _ABOUT_AGE.search(text[text.rfind('\n', 0, start) + 1:start]) or _AGE_AFTER.match(text, end):
            continue
        count = _count(match.group('count'))
        unit = match.group('unit').lower()
        months = count * 12 if unit in ('tahun', 'thn') else count
        value = None if is_question(text, end) else months
        found.append(finding(text, 'minimum_commitment', value, start, end,
                             room=room_scope(text, start, end), unit='months'))
    return found


# --- bathroom, vacancy, distance -----------------------------------------

_BATH_SIDE = r'(?:dalam|dalem|dlm|luar|bersama|sharing|shared)'
_BATH_PREFIX = r'(?:(?:kamar|kmr|km|k)\.?\s*mandi|k\.?m\b\.?|toilet|wc)'
_BATHROOM = _re(
    r'(?<!\d)(?<!\d )(?<!\w)' + _BATH_PREFIX + r'\s*[:\-]?\s*(?:(?:ada\s+)?di\s+)?'
    r'(?P<side>' + _BATH_SIDE + r'|terhubung)\b(?P<other>\s*(?:/|atau)\s*' + _BATH_SIDE + r'\b)?'
    r'|\b(?P<en_side>private|ensuite|en-suite|shared)\s+bath(?:room)?\b')
_BATH_VALUES = {
    'dalam': 'inside', 'dalem': 'inside', 'dlm': 'inside', 'terhubung': 'inside',
    'private': 'inside', 'ensuite': 'inside', 'en-suite': 'inside',
    'luar': 'outside',
    'bersama': 'shared', 'sharing': 'shared', 'shared': 'shared',
}
_BATH_DENIED = _re(r'\b(?:tidak|tdk|bukan|tanpa|belum|no)\s+(?:(?:ada|pakai|punya)\s+)?$')

_ROOM_WORD = r'(?:(?:tipe\s+)?(?:deluxe|reguler|regular|standar|premium|vip)\s+)?'
_NOW = r'(?:(?:sudah|sdh|udah|lagi|sedang|saat\s+ini|semua|semuanya)\s+)*'
_FULL_TAIL = (
    r'(?:penuh|habis|terisi\s+semua|full(?:\s+booked\b'
    r'|(?=[ \t]*(?:[,.;!)\-\n]|$|\b(?:saat\s+ini|semua|bulan|untuk|utk|bisa|silakan|tapi|namun|kecuali|ya|kak|gan)\b))))')
_FULL = _re(
    r'\b(?:(?:kamar|kmr)\s+' + _ROOM_WORD + _NOW + _FULL_TAIL +
    r'|full(?:y)?[\s-]*booked'
    r'|(?:sudah|sdh|udah)\s+' + _FULL_TAIL +
    r'|(?:tidak|tdk)\s+ada\s+(?:kamar|kmr)\s+(?:yang\s+)?(?:kosong|tersedia)'
    r'|(?:kamar|kmr)\s+' + _ROOM_WORD + r'(?:tidak|tdk|belum)\s+tersedia)\b')
_AVAILABLE = _re(
    r'\b(?:(?:masih\s+)?(?:ada|tersedia)\s+(?:(?:' + _COUNT + r')\s+)?(?:kamar|kmr|slot\s+kamar|unit\s+kamar)'
    r'(?:\s+kost?)?(?:\s+(?:kosong|tersedia|available|ready))?(?!\s*(?:mandi|tidur))'
    r'|(?:sisa|tersisa)\s+(?:' + _COUNT + r')\s+(?:kamar|kmr|slot|unit)\b'
    r'|(?:kamar|kmr)\s+ada\s+(?:(?:' + _COUNT + r')\s+)?kosong\b'
    r'|(?:kamar|kmr)\s+' + _ROOM_WORD + r'(?:masih\s+)?(?:tersedia|kosong|available|ready))\b')
_WAITLIST = _re(r'\b(?:wait(?:ing)?[\s-]*list|daftar\s+tunggu|inden)\b')
_VACANCY_DENIED = _re(r'\b(?:belum|tidak|tdk|bukan)\s+$')

_MODE = r'(?:jalan\s+kaki|berjalan\s+kaki|(?:naik\s+|by\s+)?(?:motor|mobil))'
_AMOUNT = (r'(?<![\d.,])(?P<amount>\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)\s*'
           r'(?P<unit>menit|mnt|min|meter|mtr|km|m)\b(?:\s+(?P<mode>' + _MODE + r'))?')
_PLACE = (r'(?P<place>(?:(?:stasiun|halte|st\.)\s+)?[A-Za-z][\w\'\-]*'
          r'(?:[ \t]+(?-i:[A-Z])[\w\-]*){0,2})')
_NEARBY = _re(
    r'\b(?:dekat|deket|dkt|near)\s+(?:(?:dengan|ke)\s+)?' + _PLACE +
    r'(?:\s*[,\-–(:]?\s*(?:(?:hanya|cuma|sekitar)\s+|±\s*)?' + _AMOUNT + r')?')
_FROM_PLACE = _re(_AMOUNT + r'\s+(?:ke|dari|menuju)\s+' + _PLACE)


def find_bathrooms(text: str) -> list[Finding]:
    """Bathroom scope, kept per room type."""
    found = []
    for match in _BATHROOM.finditer(text):
        start, end = match.span()
        side = (match.group('side') or match.group('en_side')).lower()
        value = _BATH_VALUES[side]
        denied = _BATH_DENIED.search(text, max(0, start - 24), start)
        if denied:
            start, value = denied.start(), None
        elif match.group('other') or is_question(text, end):
            value = None
        found.append(finding(text, 'bathroom', value, start, end, room=room_scope(text, start, end)))
    return found


def find_vacancy(text: str) -> list[Finding]:
    """Advertised availability and waitlist offers."""
    found = []
    for pattern, stated in ((_FULL, 'full'), (_AVAILABLE, 'available')):
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(item.start < end and start < item.end for item in found):
                continue
            value = stated
            denied = _VACANCY_DENIED.search(text, max(0, start - 12), start)
            if denied:
                start, value = denied.start(), None
            elif is_question(text, end):
                value = None
            found.append(finding(text, 'vacancy', value, start, end,
                                 room=room_scope(text, start, end)))
    found.extend(finding(text, 'waitlist', 'offered', m.start(), m.end(),
                         room=room_scope(text, m.start(), m.end()))
                 for m in _WAITLIST.finditer(text))
    return sorted(found, key=lambda item: item.start)


def _distance(match: re.Match) -> tuple[int | None, str | None, str | None]:
    amount = match.group('amount')
    if amount is None:
        return None, None, None
    unit = match.group('unit').lower()
    if re.fullmatch(r'\d{1,3}(?:\.\d{3})+', amount):
        number = Decimal(amount.replace('.', ''))
    else:
        number = Decimal(amount.replace(',', '.'))
    if unit == 'km':
        number *= 1000
    mode = (match.group('mode') or '').lower()
    mode = ('walk' if 'kaki' in mode else 'motorcycle' if 'motor' in mode
            else 'car' if 'mobil' in mode else None)
    value = int(number) if number == int(number) else None
    return value, 'minutes' if unit in ('menit', 'mnt', 'min') else 'meters', mode


def find_distance_claims(text: str) -> list[Finding]:
    """Marketing proximity claims, recorded as claims and never as routes."""
    found: list[Finding] = []
    for pattern in (_NEARBY, _FROM_PLACE):
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(item.start < end and start < item.end for item in found):
                continue
            value, unit, mode = _distance(match)
            found.append(finding(text, 'distance_claim', value, start, end,
                                 label=match.group('place'), unit=unit, mode=mode))
    return sorted(found, key=lambda item: item.start)


# --- conflicts -------------------------------------------------------------

def mark_conflicts(findings: list[Finding]) -> list[Finding]:
    """Flag claims that disagree within the same scope; keep every one of them.

    Ordinary rent conflicts within one room type and period. Utility, bathroom
    and vacancy claims also conflict when one of them names no room type, since
    the text does not show which one wins. A time qualifier separates claims.
    """
    keys: dict[str, list[int]] = {}
    for index, item in enumerate(findings):
        if item.value is None:
            continue
        if item.field == 'price':
            if item.kind in ('rent', 'regular') and item.period:
                keys.setdefault('price', []).append(index)
        elif item.field in ('electricity', 'water', 'bathroom', 'vacancy', 'minimum_commitment'):
            keys.setdefault(item.field, []).append(index)

    clashing: set[int] = set()
    for field, indexes in keys.items():
        for position, i in enumerate(indexes):
            a = findings[i]
            for j in indexes[position + 1:]:
                b = findings[j]
                if field == 'price':
                    same = (a.room, a.period, a.period_months) == (b.room, b.period, b.period_months)
                else:
                    same = a.when == b.when and (a.room == b.room or None in (a.room, b.room))
                if same and (a.value, a.cap_kwh, a.cap_idr) != (b.value, b.cap_kwh, b.cap_idr):
                    clashing.update((i, j))
    return [replace(item, status=CONFLICTING) if index in clashing else item
            for index, item in enumerate(findings)]


def extract(text: str) -> list[Finding]:
    """Every claim the rules can read from ``text``, ordered by position."""
    money = _money_findings(text)
    found = [item for item in money if item.field != 'deposit']
    found += find_deposits(text, money)
    found += find_payment_terms(text)
    found += find_minimum_commitment(text)
    found += find_utilities(text)
    found += find_bathrooms(text)
    found += find_vacancy(text)
    found += find_distance_claims(text)
    found.sort(key=lambda item: (item.start, item.end, item.field))
    return mark_conflicts(found)


__all__ = ['CONFLICTING', 'STATED', 'UNKNOWN', 'Finding', 'extract', 'find_bathrooms',
           'find_deposits', 'find_distance_claims', 'find_minimum_commitment',
           'find_payment_terms', 'find_prices', 'find_utilities', 'find_vacancy',
           'mark_conflicts']
