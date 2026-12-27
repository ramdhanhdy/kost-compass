"""What the Detail page shows beside the price: photos, facilities and house rules, in the same words for every site.

Facts are ``{key: note}``. A key is present only when the ad states it, and the note may be empty.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from typing import Any

from .redact import redact

Facts = dict[str, str]

_ROOM_TICKS = {'AIR_CONDITIONER': 'ac', 'PRIVATE_BATHROOM': 'bath', 'WATER_HEATER': 'hot', 'WARDROBE': 'wardrobe', 'TABLE': 'desk',
               'TELEVISION': 'tv', 'REFRIGERATOR': 'fridge', 'BALCONY': 'balcony'}
_SHARED_TICKS = {'WIFI': 'wifi', 'KITCHEN_ROOM': 'kitchen', 'STOVE': 'kitchen', 'SERVICE_LAUNDRY': 'laundry', 'SERVICE_CLEANING': 'cleaning',
                 'PARKING_MOTORBIKE': 'moto', 'PARKING_CAR': 'car', 'CCTV': 'cctv', 'SECURITY_STAFF': 'guard', 'REFRIGERATOR': 'fridge',
                 'LIVING_ROOM': 'living', 'SOFA': 'living', 'SUN_DRYING_ROOM': 'drying', 'LIFT': 'lift', 'FACILITY_POOL': 'pool'}
_RULE_TICKS = {'24_HOUR_ACCESS': 'open', 'GUEST_ALLOWED': 'guest', 'GUEST_STAYOVER_ALLOWED': 'stay', 'MARRIED_COUPLE': 'couple',
               'CHILDREN_ALLOWED': 'child', 'CAN_CARRY_PETS': 'pet', 'NO_SMOKING': 'nosmoke'}
_ROOM_WORDS = {'ac': r'\bac\b', 'bath': r'(?:kamar|km\.?) mandi (?:di )?dalam(?!: tidak)', 'hot': r'air panas|water heater|pemanas air',
               'bed': r'\bkasur|spring ?bed|\bbed\b|tempat tidur', 'window': r'jendela', 'wardrobe': r'\blemari(?! dapur)',
               'desk': r'\bmeja\b(?! makan)', 'tv': r'\btv\b|televisi', 'balcony': r'\bbalkon'}
_SHARED_WORDS = {'wifi': r'wi-?fi|internet', 'kitchen': r'\bdapur|kitchen|kompor', 'laundry': r'mesin cuci|laundry(?! koin)',
                 'cleaning': r'cleaning|pembantu|dibersihkan', 'moto': r'parkir(?:an)? (?:sepeda )?motor|motor parkir|lahan parkir',
                 'car': r'parkir(?:an)? mobil', 'cctv': r'cctv', 'guard': r'satpam|security|sekuriti|penjaga', 'fridge': r'\bkulkas',
                 'living': r'ruang (?:tamu|santai|bersama)|lounge', 'drying': r'jemur', 'lift': r'\blift\b', 'pool': r'kolam renang'}
_DENIED = re.compile(r'(?:tidak|tdk|tanpa|\bno\b|belum|non|bukan)[\s\w]{0,14}$', re.I)
_SIDES = re.compile(
    r'(?:luas|ukuran)[^\n]{0,14}?(\d(?:[.,]\d+)?)\s*m?\s*[x×]\s*(\d(?:[.,]\d+)?)(?!\d|\s*cm)'
    r'|(?<![\d.,])(\d(?:[.,]\d+)?)\s*(?:m\s*)?[x×]\s*(\d(?:[.,]\d+)?)\s*m(?:eter)?\b', re.I)


def ticked(items: Iterable[Mapping[str, Any]] | None, *, shared: bool = False) -> tuple[Facts, Facts]:
    """Facilities and rules a site stores as ticked boxes."""
    facts: Facts = {}
    rules: Facts = {}
    table = _SHARED_TICKS if shared else _ROOM_TICKS
    for item in items or ():
        key, name = item.get('attrId') or '', item.get('name') or item.get('attrName') or ''
        if not item.get('valueBool'):
            continue
        note = _tidy(item.get('displayString'))
        if re.search(r'_BED(?:_\d+)?$', key) and 'EXTRA' not in key and not shared:
            size = re.search(r'(\d+)x(\d+)', name)
            kind = name.split(' Bed')[0].lower().replace('full size', 'full')
            facts['bed'] = f'Kasur {kind}' + (f' {size[1]}\u00a0×\u00a0{size[2]}' if size else '')
        elif key.startswith('WINDOW_') and not shared:
            if key == 'WINDOW_OUTSIDE' or 'window' not in facts:
                facts['window'] = 'Jendela ke ' + ('luar' if key == 'WINDOW_OUTSIDE' else 'dalam')
        elif key in table:
            facts[table[key]] = _amount(table[key], note) or facts.get(table[key], '')
        elif key in _RULE_TICKS and (rule := _rule(_RULE_TICKS[key], note)) is not None:
            rules[_RULE_TICKS[key]] = rule
    return facts, rules


def worded(text: str) -> tuple[Facts, Facts, Facts]:
    """Room facilities, shared facilities and rules from an ad that only has prose."""
    room = {key: '' for key, pattern in _ROOM_WORDS.items() if _stated(pattern, text)}
    if 'window' in room:
        side = re.search(r'jendela[^\n]{0,14}(luar|dalam)', text, re.I)
        room['window'] = f'Jendela ke {side[1].lower()}' if side else ''
    return room, {key: '' for key, pattern in _SHARED_WORDS.items() if _stated(pattern, text)}, _rules_in(text)


def room_size(text: str, square_metres: Any = None) -> str | None:
    """The site's own floor area, or the sides the ad writes."""
    try:
        area = float(square_metres or 0)
    except ValueError:
        area = 0
    if area > 3:
        return f'{area:g}\u00a0m²'.replace('.', ',')
    found = _SIDES.search(text)
    sides = [side.replace('.', ',') for side in found.groups() if side] if found else []
    return '\u00a0×\u00a0'.join(sides) + '\u00a0m' if sides and '0' not in sides else None


def pictures(medias: Iterable[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    """The site's gallery without videos and 360 degree views."""
    return [{'u': m['url']} | ({'l': m['label']} if m.get('label') and not m['label'].startswith('360') else {})
            for m in medias or () if m.get('type') == 'IMAGE' and m.get('url')]


def _tidy(text: Any) -> str:
    plain = html.unescape(re.sub(r'<[^>]+>', ' ', str(text or '')))
    return re.sub(r'\s+', ' ', redact(plain).text).strip(' .')


def _amount(key: str, note: str) -> str:
    if key in ('moto', 'car'):
        return 'berbayar' if 'bayar' in note.lower() else ''
    if key not in ('laundry', 'cleaning') or not note[:1].isdigit():
        return ''
    short = re.sub(r'^(\d+)\s*kg\s*/?\s*', r'\1 kg/', note.lower())
    short = re.sub(r'^(\d+)\s*(?:x|kali)\s*/?\s*(?:se)?', r'\1x/', short).replace('/month', '/bulan').replace('/week', '/minggu').strip('/')
    return short if len(short) < 16 else ''


def _stated(pattern: str, text: str) -> bool:
    """The words appear at least once without a denial before them on the same line."""
    return any(not _DENIED.search(text[text.rfind('\n', 0, m.start()) + 1:m.start()]) for m in re.finditer(pattern, text, re.I))


def _rule(rule: str, note: str) -> str | None:
    """One wording for one rule. None when the note does not say what the rule is."""
    low = note.lower()
    hour = re.search(r'(?:jam|sampai|pukul)\s*(\d{1,2})', low)
    fee = re.search(r'(?:rp|idr)\.?\s*([\d.]+)', low)
    if rule == 'guest':
        parts = [f'sampai pukul {int(hour[1]) + (12 if int(hour[1]) < 12 else 0)}.00'] if hour else []
        if 'lawan jenis' in low:
            parts.append('lawan jenis tidak boleh masuk kamar')
        elif re.search(r'tidak diperbolehkan[^.]*kamar', low):
            parts.append('tidak boleh masuk kamar')
        text = ', '.join(parts)
        return text[:1].upper() + text[1:] or None
    if rule == 'stay':
        amount = int(re.sub(r'\D', '', fee[1]) or 0) if fee else 0
        amount *= 1000 if amount < 1000 else 1
        cost = f'Rp{amount:,}/malam'.replace(',', '.') if amount else ''
        days = re.search(r'(\d+) hari', low)
        limit = (f'Gratis sampai {days[1]} hari, lalu {cost}' if cost else f'Maksimal {days[1]} hari') if days else cost
        who = ('Hanya sesama jenis atau keluarga kandung' if re.search('sesama jenis|sejenis', low)
               else 'Hanya keluarga' if re.search('hanya[^.]*keluarga', low) else '')
        return '. '.join(part for part in (limit, who) if part) or None
    if rule == 'child':
        if not re.search(r'minimal 4|^4 tahun|4 tahun ke atas|>\s*4', low):
            return ''
        return 'Mulai umur 4 tahun' + (', bayar tambahan' if re.search('bayar|biaya', low) else '')
    if rule == 'open' and hour:  # "24 hours, at most until 11 pm" contradicts itself
        return None
    return {'couple': 'Bawa surat nikah' if 'surat nikah' in low else '', 'pet': 'Hanya kucing' if 'kucing' in low else ''}.get(rule, '')


def _rules_in(text: str) -> Facts:
    def has(pattern: str) -> bool:
        return re.search(pattern, text, re.I) is not None

    rules: Facts = {}
    if has(r'tidak ada jam malam|(?:akses|bebas|buka|free)[^\n]{0,10}24 ?jam|bebas jam malam|no curfew'):
        rules['open'] = ''
    elif has(r'ada jam malam|jam malam\s*[:=]?\s*\d|(?:pagar|gerbang|pintu)[^\n]{0,20}(?:ditutup|dikunci|tutup)'):
        hour = re.search(r'jam malam[^\n]{0,12}?(\d{1,2})', text, re.I)
        rules['curfew'] = f'Pukul {int(hour[1])}.00' if hour and 0 < int(hour[1]) <= 24 else ''
    if has(r'tidak (?:untuk|menerima|boleh)[^\n]{0,12}(?:pasutri|suami)|(?:pasutri|suami istri)[^\n]{0,6}(?:tidak|dilarang)'):
        rules['nocouple'] = ''
    elif _stated(r'pasutri|suami.?istri', text):
        rules['couple'] = ''
    if has(r'(?:tidak|dilarang|no)\s[^\n]{0,24}(?:hewan|pets?\b|peliharaan)'):
        rules['nopet'] = ''
    if has(r'(?:tidak|dilarang|no)\s[^\n]{0,16}(?:rokok|smoking)'):
        rules['nosmoke'] = ''
    if has(r'tidak boleh (?:bawa|membawa) anak'):
        rules['nochild'] = ''
    if has(r'lawan jenis[^\n]{0,24}(?:dilarang|tidak)|(?:dilarang|tidak)[^\n]{0,30}lawan jenis|cowok tunggu di ?luar'):
        rules['guest'] = 'Lawan jenis tidak boleh masuk kamar'
    return rules
