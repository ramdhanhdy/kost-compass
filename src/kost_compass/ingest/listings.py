"""Collected listings as contract offers.

Input is one ``listing`` from ``marts.fct_active_offers``: the price a site shows in its own
price field, a checked map point and the redacted listing text. Rent comes only from the price box, because free text mixes
room rent with guest fees and prices of other rooms. Everything else is read from the text,
and every value cites the characters it came from.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from math import ceil
from typing import Any

from ..contracts import (
    CONTRACT_VERSION, ClaimField, OfferBundle, Unit, format_idr, parse_json, text_digest,
)
from ..geo import haversine_km

SOURCES = {'mamikos': 'Mamikos', 'infokost': 'Infokost', 'pinhome': 'Pinhome', 'sewakost': 'SewaKost',
           'rukita': 'Rukita', 'cove': 'Cove'}

ROOM_LABELS = {'putri': 'Kost putri', 'putra': 'Kost putra', 'campur': 'Kost campur', None: 'Kost'}

# Places a renter may travel to regularly: public landmarks, not anyone's address.
DESTINATIONS = {
    'scbd': ('SCBD', -6.2252, 106.8087),
    'sudirman': ('Sudirman (Dukuh Atas)', -6.2008, 106.8228),
    'thamrin': ('Thamrin (Bundaran HI)', -6.1950, 106.8227),
    'kuningan': ('Mega Kuningan', -6.2297, 106.8266),
    'blok-m': ('Blok M', -6.2443, 106.8006),
    'tb-simatupang': ('TB Simatupang', -6.2925, 106.8030),
    'atma-jaya': ('Kampus Atma Jaya Semanggi', -6.2189, 106.8148),
    'al-azhar': ('Kampus Al Azhar Indonesia', -6.2356, 106.7993),
    'upn': ('Kampus UPN Veteran Pondok Labu', -6.3158, 106.7951),
    'pancasila': ('Kampus Universitas Pancasila', -6.3389, 106.8335),
    'ui': ('Kampus UI Depok', -6.3606, 106.8272),
    'monas': ('Monas', -6.1754, 106.8272),
    'gambir': ('Stasiun Gambir', -6.1766, 106.8306),
    'ui-salemba': ('Kampus UI Salemba', -6.1941, 106.8474),
    'yarsi': ('Kampus YARSI', -6.1697, 106.8698),
    'unj': ('Kampus UNJ Rawamangun', -6.1948, 106.8782),
    'uki': ('Kampus UKI Cawang', -6.2489, 106.8723),
    'pulogadung': ('Kawasan Industri Pulogadung', -6.2062, 106.9155),
    'binus': ('Kampus Binus Anggrek', -6.2019, 106.7812),
    'untar': ('Kampus Untar Grogol', -6.1689, 106.7903),
    'trisakti': ('Kampus Trisakti Grogol', -6.1678, 106.7903),
    'esa-unggul': ('Kampus Esa Unggul Kebon Jeruk', -6.1857, 106.7789),
    'mercu-buana': ('Kampus Mercu Buana Meruya', -6.2097, 106.7390),
    'central-park': ('Central Park', -6.1773, 106.7915),
    'kelapa-gading': ('Mal Kelapa Gading', -6.1574, 106.9084),
    'pik': ('Pantai Indah Kapuk', -6.1089, 106.7392),
    'priok': ('Pelabuhan Tanjung Priok', -6.1046, 106.8805),
}

# Planning figures, not measurements. The app says so and the renter can override the result.
ROAD_FACTOR = 1.3  # road distance over straight line
MINUTES_PER_KM, MINUTES_FIXED = 3, 5  # 20 km/h in traffic, plus waiting or parking
_FARES = {'ride_hailing': (11_000, 2_700), 'motorcycle': (2_500, 250)}  # least per trip, per km


@dataclass(frozen=True, slots=True)
class _Span:
    start: int
    end: int


_FACILITIES = (
    ('private_bathroom', True, r'\b(?:kamar|kmr|km|k)\.?\s*mandi\s*(?:di\s*)?dalam\b(?!\s*tidak\b|\s*(?:atau|/)\s*(?:di\s*)?luar)'
                               r'|\bkm\.?\s*dalam\b|\bprivate\s+bathroom\b|\bkamar\s*mandi\s*terhubung\b'),
    ('private_bathroom', False, r'\b(?:kamar|kmr|km|k)\.?\s*mandi\s*(?:dan\s*dapur\s*)?(?:(?:di\s*)?(?:luar|bersama|sharing)\b|(?:di\s*)?sebelahnya\s*\(luar\)'
                                r'|dalam\s*tidak\b)|\bkm\.?\s*luar\b'),
    ('air_conditioning', True, r'(?<![\w-])(?:full\s*)?AC(?![\w-])(?!\s*\n\s*Tidak)'),
    ('internet', True, r'\bwi-?fi\b(?!\s*\n\s*tidak)'),
    ('parking_motorcycle', True, r'\bparkir(?:an)?\s*motor\b|\bgarasi\s*motor\b'),
    ('parking_car', True, r'\bparkir(?:an)?\s*mobil\b(?!\s*\+)'),
    ('kitchen', True, r'\bdapur\b'),
    ('access_24h', True, r'\b(?:akses|bebas)\s*24\s*jam\b'),
)
# One line of a form that several sites use. Text after "termasuk" can take it back, or show it was never filled in.
_BOTH_IN = r'listrik\s*(?:dan|&)\s*air\s*:\s*\[?(?:sudah\s*)?termasuk\b(?![^\n]*(?:tidak|tdk|namun|tapi))'
_ELECTRICITY_OUT = re.compile(
    r'(?:tidak|belum|tdk|blm)\s*(?:termasuk|include)\s*(?:biaya\s*)?listrik|(?:listrik|token)[^\n.]{0,25}?'
    r'(?:sendiri|token|bayar|ditanggung|belum termasuk|tidak termasuk|terpisah)|token\s*listrik|\(token\)'
    r'|\btoken\s*masing-masing|\belectricity\s+(?:is\s+)?not\s+included', re.I)
_ELECTRICITY_IN = re.compile(
    r'(?<!tidak )(?<!belum )(?:sudah\s*)?(?:termasuk|include[ds]?|free|gratis)\s*(?:[\w/]+\s*[,&+]\s*){0,4}(?:dan\s*)?listrik\b'
    r'|listrik(?!\s*untuk)[^\n.]{0,12}?(?<!tidak )(?<!belum )(?:sudah termasuk|gratis|free)'
    r'|\belectricity\s+(?:is\s+)?included|' + _BOTH_IN, re.I)
_WATER_IN = re.compile(
    r'(?<!tidak )(?<!belum )(?:termasuk|include[ds]?|free|gratis)\s*(?:[\w/]+\s*[,&+]\s*){0,4}(?:dan\s*)?air\b(?!\s*panas)|' + _BOTH_IN, re.I)
_DEPOSIT = re.compile(
    r'deposit(?:/jaminan)?(?:\s*\([^)\n]{1,40}\))?(?:\s*(?:sebesar|senilai|:))?\s*(?:rp\.?\s*)?(?P<n>\d(?:[\d.,]*\d)?)(?:\s*(?P<u>(?:juta|jt|ribu|rb|k)(?![a-z])|%))?', re.I)
_DEPOSIT_RENT = re.compile(r'deposit\s*(?:sebesar\s*)?(?:1\s*bulan|biaya\s*sewa\s*bulanan)', re.I)
_DEPOSIT_NONE = re.compile(r'deposit\s*:?\s*(?:0(?![\d.,])|\(?tidak ada\)?)|\btanpa\s+deposit\b', re.I)
_REFUNDABLE = re.compile(r'deposit\s*\(refundable\)', re.I)
_MINIMUM = re.compile(r'(?<!diskon sewa )\bmin(?:imal|imum|\.)?\s*(?:kost?|sewa)?\s*(?P<n>\d{1,2})\s*(?:bulan|bln)\b', re.I)
# "Full" also describes beds and furniture, so it must end the phrase.
_FULL = re.compile(r'\bkamar[ \t]*(?:sudah[ \t]+|sedang[ \t]+)?(?:penuh|full(?=[ \t]*(?:[.,!)\n]|$)))', re.I)
_VACANT = re.compile(
    r'\b(?:ada|tersedia|sisa)[ \t]+(?:(?:\d+|satu|dua|tiga|empat|lima)[ \t]+)?kamar[ \t]+(?:kost?[ \t]+)?kosong\b'
    r'|\bkamar[ \t]+ada[ \t]+(?:\d+[ \t]+)?kosong\b|\bhanya[ \t]+sisa[ \t]+\d+', re.I)


def distances(row: Mapping[str, Any]) -> dict[str, float]:
    """Straight-line kilometres to each destination."""
    if row['lat'] is None:
        return {}
    return {key: round(haversine_km(row['lat'], row['lon'], lat, lon), 1) for key, (_, lat, lon) in DESTINATIONS.items()}


def _amount(number: str, unit: str | None) -> int | None:
    unit = (unit or '').lower()
    try:
        if unit in ('juta', 'jt'):
            number = number.strip('.,')
            if not re.fullmatch(r'\d{1,3}\.\d{1,2}', number):  # "1.5jt" uses the dot as a decimal mark
                number = number.replace('.', '').replace(',', '.')
            return round(float(number) * 1_000_000)
        value = int(re.sub(r'\D', '', number))
    except ValueError:
        return None
    return value * 1000 if unit in ('ribu', 'rb', 'k') else value


_STATES = {'available': 'Status di halaman iklan: tersedia', 'full': 'Status di halaman iklan: penuh'}


def _price_box(row: Mapping[str, Any]) -> str | None:
    if row['price_idr'] is None:
        return None
    period = {'month': ' per bulan', 'year': ' per tahun'}[row['price_period']] if row['price_period_stated'] else ''
    promo = f", promo {format_idr(row['promo_idr'])}" if row['promo_idr'] is not None else ''
    return ('mulai ' if row['from_price'] else '') + format_idr(row['price_idr']) + period + promo


class _Builder:
    def __init__(self, row: Mapping[str, Any]):
        self.row, self.id = row, row['id']
        self.box = _price_box(row)
        lines = [f'Harga di halaman iklan: {self.box or "tidak tercantum"}']
        if row['minimum_months']:
            lines.append(f"Minimum sewa {row['minimum_months']} bulan")
        if row['availability'] in _STATES:
            lines.append(_STATES[row['availability']])
        self.head = '\n'.join(lines)
        self.text = f"{self.head}\n{row['text']}".strip()
        self.parser = 'listings-2'
        self.sha = text_digest(self.text)
        self.claims: list[dict] = []

    def claim(self, field: ClaimField, span: _Span | re.Match[str], value: object, unit: Unit,
              status: str = 'observed', subject: str | None = None) -> str:
        start, end = (span.start, span.end) if isinstance(span, _Span) else span.span()
        claim_id = f'{self.id}-{len(self.claims) + 1}'
        self.claims.append({
            'claim_id': claim_id, 'observation_id': f'obs-{self.id}', 'subject_id': subject or self.id,
            'field': field, 'raw_value': self.text[start:end], 'normalized_value': value, 'unit': unit,
            'status': status, 'method': 'rule', 'evidence_ref': {
                'kind': 'text_span', 'sha256': self.sha, 'text_id': f'txt-{self.id}', 'start': start, 'end': end,
                'quote': self.text[start:end]}})
        return claim_id

    def body(self, pattern: re.Pattern[str]) -> re.Match[str] | None:
        return pattern.search(self.text)

    def charge(self, category: str, **values: object) -> dict:
        return {'charge_id': f'{self.id}-{category}', 'offer_version': 1, 'category': category,
                'treatment': 'payable', 'amount_idr': None, 'cadence': 'monthly', 'due_at': 'during_month',
                'status': 'unknown', **values}

    def charges(self) -> list[dict]:
        row, price = self.row, self.row['price_idr']
        start = len('Harga di halaman iklan: ')
        box = _Span(start, start + len(self.box)) if self.box else None
        yearly = row['price_period'] == 'year'
        rent = self.charge('rent', due_at='signing', cadence='per_interval' if yearly else 'monthly')
        if price is not None and box:
            # Without a stated period, a room price in this range is taken as monthly and marked so.
            status = 'observed' if row['price_period_stated'] else 'inferred'
            unit = Unit.IDR_PER_YEAR if yearly else Unit.IDR_PER_MONTH
            rent |= {'amount_idr': price, 'status': status,
                     'claim_ids': [self.claim(ClaimField.RENT_ORDINARY, box, price, unit, status)]}
        charges = [rent]
        if row['promo_idr'] is not None and price is not None and box:
            charges.append(self.charge(
                'promo_rent', amount_idr=row['promo_idr'], status='observed', due_at='signing', to_month=1,
                promo_eligibility='confirmed',
                claim_ids=[self.claim(ClaimField.RENT_PROMO, box, row['promo_idr'], Unit.IDR_PER_MONTH)]))
        out, inside = self.body(_ELECTRICITY_OUT), self.body(_ELECTRICITY_IN)
        if out and inside and not (out.start() < inside.end() and inside.start() < out.end()):
            charges.append(self.charge('electricity', status='conflicting', claim_ids=[
                self.claim(ClaimField.ELECTRICITY_BILLING, out, 'separate', Unit.LABEL, 'conflicting'),
                self.claim(ClaimField.ELECTRICITY_BILLING, inside, 'included', Unit.LABEL, 'conflicting')]))
        elif out:
            charges.append(self.charge('electricity', claim_ids=[
                self.claim(ClaimField.ELECTRICITY_BILLING, out, 'separate', Unit.LABEL)]))
        elif inside:
            charges.append(self.charge(
                'electricity', treatment='included', included_in=rent['charge_id'], status='observed',
                claim_ids=[self.claim(ClaimField.ELECTRICITY_BILLING, inside, 'included', Unit.LABEL)]))
        if water := self.body(_WATER_IN):
            charges.append(self.charge(
                'water', treatment='included', included_in=rent['charge_id'], status='observed',
                claim_ids=[self.claim(ClaimField.WATER_BILLING, water, 'included', Unit.LABEL)]))
        if deposit := self.deposit(price):
            charges.append(deposit)
        return charges

    def deposit(self, price: int | None) -> dict | None:
        terms = {'cadence': 'one_time', 'due_at': 'signing', 'refundable': 'unknown'}
        monthly = price if self.row['price_period'] == 'month' else None
        if none := self.body(_DEPOSIT_NONE):
            return self.charge('deposit', amount_idr=0, status='observed', **terms,
                               claim_ids=[self.claim(ClaimField.DEPOSIT, none, 0, Unit.IDR)])
        if self.body(_REFUNDABLE):
            terms['refundable'] = 'refundable'
        found, amount, status = self.body(_DEPOSIT), None, 'observed'
        if found and found['u'] == '%':
            percent = int(re.sub(r'\D', '', found['n']) or 0)
            amount, status = (monthly * percent // 100 if monthly and percent <= 300 else None), 'inferred'
        elif found:
            amount = _amount(found['n'], found['u'])
            if amount is not None and not 50_000 <= amount <= 20_000_000:
                amount = None
        if amount is None and (found := self.body(_DEPOSIT_RENT)):
            amount, status = monthly, 'inferred'
        if found is None or amount is None:
            return None
        return self.charge('deposit', amount_idr=amount, status=status, **terms,
                           claim_ids=[self.claim(ClaimField.DEPOSIT, found, amount, Unit.IDR, status)])

    def facilities(self) -> list[dict]:
        found: dict[str, list[tuple[bool, re.Match[str]]]] = {}
        for facility, present, pattern in _FACILITIES:
            flags = 0 if facility == 'air_conditioning' else re.I
            if match := re.search(pattern, self.text, flags):
                found.setdefault(facility, []).append((present, match))
        facts = []
        for facility, hits in found.items():
            clash = len({present for present, _ in hits}) > 1
            status = 'conflicting' if clash else 'observed'
            ids = [self.claim(ClaimField.FACILITY, match, present, Unit.BOOLEAN, status, f'room-{self.id}')
                   for present, match in hits]
            facts.append({'facility': facility, 'present': None if clash else hits[0][0], 'status': status,
                          'claim_ids': ids})
        return facts

    def routes(self) -> list[dict]:
        row, routes = self.row, []
        for key, straight in distances(row).items():
            km = straight * ROAD_FACTOR
            minutes = ceil(MINUTES_FIXED + km * MINUTES_PER_KM)
            for mode, (least, per_km) in _FARES.items():
                cost = max(least, per_km * km) if mode == 'ride_hailing' else least + per_km * km
                leg = int(round(cost / 500) * 500)
                routes.append({
                    'route_id': f'{self.id}-{key}-{mode}', 'origin_ref': f'prop-{self.id}', 'destination_id': key,
                    'mode': mode, 'outbound_minutes': minutes, 'return_minutes': minutes, 'outbound_cost_idr': leg,
                    'return_cost_idr': leg, 'source': 'Perkiraan dari jarak garis lurus',
                    'retrieved_at': row['observed_at'], 'quality': 'user_estimate', 'cache_version': 'jarak-1'})
        return routes

    def bundle(self) -> OfferBundle:
        row, at = self.row, self.row['observed_at']
        charges, facilities = self.charges(), self.facilities()
        nothing = {'months': None, 'status': 'unknown'}
        interval = commitment = nothing
        if row['price_idr'] is not None:
            yearly = row['price_period'] == 'year'
            interval = {'months': 12 if yearly else 1, 'status': 'observed' if yearly else 'inferred',
                        'claim_ids': charges[0]['claim_ids']}
        if row['minimum_months']:
            match = re.search(r'Minimum sewa \d+ bulan', self.text)
            if match:
                commitment = {'months': row['minimum_months'], 'status': 'observed', 'claim_ids': [
                    self.claim(ClaimField.MINIMUM_COMMITMENT, match, row['minimum_months'], Unit.MONTHS)]}
        # A form's default minimum is often shorter than the one the owner wrote. Keep the longer, citing both.
        written = max(_MINIMUM.finditer(self.text, len(self.head)), key=lambda m: int(m['n']), default=None)
        if written and int(written['n']) > (commitment['months'] or 0):
            months, ids = int(written['n']), list(commitment.get('claim_ids', ()))
            status = 'inferred' if ids else 'observed'
            commitment = {'months': months, 'status': status, 'claim_ids': [
                *ids, self.claim(ClaimField.MINIMUM_COMMITMENT, written, months, Unit.MONTHS, status)]}
        availability = {'state': 'unknown', 'status': 'unknown'}
        for state, pattern in (('full', _FULL), ('available', _VACANT)):
            if match := self.body(pattern):
                availability = {'state': state, 'status': 'observed', 'claim_ids': [
                    self.claim(ClaimField.AVAILABILITY, match, state, Unit.LABEL)]}
                break
        else:
            if stated := _STATES.get(row['availability']):
                at_line = self.text.index(stated)
                availability = {'state': row['availability'], 'status': 'observed', 'claim_ids': [self.claim(
                    ClaimField.AVAILABILITY, _Span(at_line, at_line + len(stated)), row['availability'], Unit.LABEL)]}
        place = f'loc-{self.id}' if row['lat'] is not None else None
        return OfferBundle.from_dict({
            'contract_version': CONTRACT_VERSION, 'data_kind': 'real',
            'offer': {
                'offer_id': self.id, 'version': 1, 'room_type_id': f'room-{self.id}', 'observation_id': f'obs-{self.id}',
                'source_offer_key': row['url'], 'billing_interval': interval, 'charges': charges,
                'minimum_commitment': commitment, 'availability': availability},
            # The same building on another site is a second sighting, without a price of its own.
            'observations': [{
                'observation_id': f'obs-{self.id}' + (f'-{n}' if n else ''), 'source_id': seen['source'],
                'source_record_key': seen['url'], 'canonical_url': seen['url'], 'observed_at': at,
                'content_digest': self.sha, 'parser_version': self.parser, 'language': 'id', 'data_kind': 'real',
                'private_artifact_ref': None, 'policy_version': 'local-1'}
                for n, seen in enumerate([row, *row['also']])],
            'property': {'property_id': f'prop-{self.id}', 'display_name': row['title'], 'area': row['area'],
                         'location_id': place, 'resolution_status': 'provisional'},
            'room_type': {'room_type_id': f'room-{self.id}', 'property_id': f'prop-{self.id}',
                          'room_label': ROOM_LABELS[row.get('gender')] + (', harga mulai dari' if row['from_price'] else ''),
                          'facilities': facilities},
            'location': {'location_id': place, 'lat': row['lat'], 'lon': row['lon'], 'precision': 'property',
                         'source': row['source']} if place else None,
            'routes': self.routes(), 'claims': self.claims,
            'texts': [{'text_id': f'txt-{self.id}', 'observation_id': f'obs-{self.id}', 'language': 'id',
                       'text': self.text, 'sha256': self.sha}]})


def bundle_from_row(row: Mapping[str, Any]) -> OfferBundle:
    return _Builder(row).bundle()


@lru_cache(maxsize=20_000)
def bundle_from_json(listing: str) -> OfferBundle:
    """An unchanged listing is read once per process."""
    return bundle_from_row(parse_json(listing))
