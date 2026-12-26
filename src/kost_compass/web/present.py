"""Indonesian view data for the templates.

Every amount, gate, order and threshold comes from ``kost_compass.decision``. This module
only labels, formats, groups ledger lines for display and places marks on a drawing.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from itertools import combinations

from ..contracts import (
    Assessment, AssessmentStatus, Assumption, Claim, ComparisonResult, EvidenceKind, LedgerLine, Objective,
    OfferBundle, Scenario, TieKind, format_idr,
)
from ..decision import attendance_tie, sensitivity_grid, unknown_cost_threshold
from ..evidence.reconcile import reconcile

WIB = timezone(timedelta(hours=7), 'WIB')

STATUS = {'eligible': 'Sesuai', 'review': 'Perlu dicek', 'excluded': 'Tidak sesuai', 'unranked': 'Sesuai'}
STATUS_MARK = {'eligible': '✓', 'review': '?', 'excluded': '✕'}
CATEGORIES = {
    'rent': 'Sewa', 'promo_rent': 'Sewa promo', 'deposit': 'Deposit', 'electricity': 'Listrik', 'water': 'Air',
    'internet': 'Internet', 'parking': 'Parkir', 'service': 'Layanan', 'setup_fee': 'Biaya awal',
    'other': 'Biaya lain', 'travel': 'Perjalanan',
}
FACILITIES = {
    'private_bathroom': 'Kamar mandi dalam', 'air_conditioning': 'AC', 'internet': 'Internet',
    'furnished': 'Perabot', 'parking_motorcycle': 'Parkir motor', 'parking_car': 'Parkir mobil',
    'kitchen': 'Dapur', 'laundry': 'Laundry', 'access_24h': 'Akses 24 jam',
}
MODES = {
    'transit': 'Transportasi umum', 'motorcycle': 'Sepeda motor', 'car': 'Mobil', 'ride_hailing': 'Ojek/taksi daring',
    'bicycle': 'Sepeda', 'walk': 'Jalan kaki', 'mixed': 'Campuran',
}
OBJECTIVES = {
    'recurring': 'Biaya bulanan biasa termurah',
    'horizon_average': 'Rata-rata biaya selama tinggal termurah',
    'fastest_commute': 'Perjalanan tercepat',
}
EVIDENCE_STATUS = {
    'observed': 'Tercatat dari sumber', 'inferred': 'Disimpulkan', 'user_assumed': 'Perkiraan Anda',
    'unknown': 'Belum diketahui', 'conflicting': 'Bertentangan', 'not_applicable': 'Tidak berlaku',
}
METHODS = {
    'rule': 'Aturan teks', 'model': 'Model', 'manual_entry': 'Isian manual', 'structured_import': 'Impor data',
    'review': 'Tinjauan',
}
PRECISION = {'property': 'Bangunan', 'address': 'Alamat', 'area': 'Hanya area', 'unknown': 'Tidak diketahui'}
FIELDS = {
    'rent_ordinary': 'Sewa normal', 'rent_promo': 'Sewa promo', 'promo_months': 'Lama promo',
    'promo_eligibility': 'Syarat promo', 'billing_interval': 'Periode bayar', 'minimum_commitment': 'Masa sewa minimum',
    'deposit': 'Deposit', 'deposit_refundable': 'Deposit kembali', 'electricity_amount': 'Biaya listrik',
    'electricity_billing': 'Cara bayar listrik', 'electricity_cap_kwh': 'Batas listrik (kWh)',
    'water_amount': 'Biaya air', 'water_billing': 'Cara bayar air', 'internet_amount': 'Biaya internet',
    'parking_amount': 'Biaya parkir', 'service_amount': 'Biaya layanan', 'setup_fee': 'Biaya awal',
    'other_monthly': 'Biaya lain per bulan', 'facility': 'Fasilitas', 'availability': 'Ketersediaan',
    'travel_marketing': 'Klaim jarak di iklan', 'roundtrip_cost': 'Ongkos pulang-pergi',
    'roundtrip_minutes': 'Menit pulang-pergi', 'access_restriction': 'Batasan akses', 'available_from': 'Tersedia mulai',
}
_VALUES = {
    'separate': 'dibayar terpisah', 'included': 'sudah termasuk', 'capped': 'termasuk sampai batas',
    'confirmed': 'berlaku', 'ineligible': 'tidak berlaku', 'unknown': 'belum diketahui',
    'available': 'tersedia', 'full': 'penuh',
}
_BAR_GROUPS = (('sewa', 'Sewa'), ('biaya', 'Biaya lain'), ('jalan', 'Perjalanan'))


def rupiah(amount: int | None) -> str:
    return 'Belum diketahui' if amount is None else format_idr(amount)


def when(moment: datetime) -> str:
    return moment.astimezone(WIB).strftime('%d-%m-%Y %H.%M WIB')


def days_text(days: Fraction) -> str:
    if days.denominator == 1:
        return str(days.numerator)
    return f'{float(days):.2f}'.replace('.', ',') + f' ({days.numerator}/{days.denominator})'


def current_observation(offer: OfferBundle):
    return next(o for o in offer.observations if o.observation_id == offer.offer.observation_id)


def plain(text: str) -> str:
    """Drop the per-item simulation tag of demo records; the page header already says it once."""
    return text.removesuffix(' (simulasi)')


def offer_name(offer: OfferBundle) -> str:
    return plain(offer.property.display_name) if offer.property else offer.offer_id


def assessments(result: ComparisonResult) -> tuple[Assessment, ...]:
    """Every offer: ranked first, then unranked, to check and excluded."""
    return (*result.eligible, *result.unranked, *result.review, *result.excluded)


def missing_items(assessment: Assessment) -> str:
    return ', '.join(dict.fromkeys(CATEGORIES.get(c.category, c.category).lower() for c in assessment.unknown_costs))


def reason(assessment: Assessment) -> str:
    notes = assessment.reasons or assessment.flags
    return notes[0].message if notes else 'Lolos semua syarat aktif'


def rows(result: ComparisonResult, offers: dict[str, OfferBundle]) -> list[dict]:
    built = []
    for rank, item in enumerate(assessments(result), 1):
        offer = offers[item.offer_id]
        room = offer.room_type
        rent = next((c for c in offer.offer.charges if c.category == 'rent'), None)
        observed = current_observation(offer).observed_at
        built.append({
            'id': item.offer_id, 'rank': rank, 'a': item, 'name': offer_name(offer),
            'room': plain(room.room_label) if room else 'Kamar belum dipastikan',
            'status': item.status.value, 'rent': rent.amount_idr if rent else None,
            'rent_interval': bool(rent) and rent.cadence == 'per_interval',
            'observed': when(observed), 'observed_sort': int(observed.timestamp()),
            'reason': reason(item), 'missing': missing_items(item),
        })
    return built


def pareto(result: ComparisonResult) -> list[str]:
    return [f'{d.offer_id} kalah dari {d.by_offer_id}: {d.by_offer_id} menghemat {format_idr(d.saves_idr)} '
            f'selama masa tinggal dan {d.saves_minutes} menit per hari kerja.' for d in result.dominated]


def locations(result: ComparisonResult, offers: dict[str, OfferBundle]) -> dict:
    """Table rows for every offer and, for those with coordinates, a schematic position."""
    table, placed = [], []
    for item in assessments(result):
        offer = offers[item.offer_id]
        place = offer.location
        table.append({
            'id': item.offer_id, 'name': offer_name(offer),
            'area': plain((offer.property and offer.property.area) or 'Belum diketahui'),
            'precision': PRECISION[place.precision.value] if place else 'Tidak ada titik',
            'km': item.commute.straight_line_km, 'minutes': item.commute.roundtrip_minutes,
        })
        if place and place.lat is not None:
            placed.append((item.offer_id, place.lat, place.lon))
    points = []
    if placed:
        lats, lons = [p[1] for p in placed], [p[2] for p in placed]
        high, wide = (max(lats) - min(lats)) or 1, (max(lons) - min(lons)) or 1
        points = [{'id': i, 'x': round(30 + 340 * (lon - min(lons)) / wide, 1),
                   'y': round(190 - 160 * (lat - min(lats)) / high, 1)} for i, lat, lon in placed]
    return {'rows': table, 'points': points}


# --- Screen 2 -------------------------------------------------------------

def _group(category: str) -> str:
    if category in ('rent', 'promo_rent'):
        return 'sewa'
    return 'jalan' if category == 'travel' else 'biaya'


def _column(title: str, lines: Iterable[LedgerLine], total: int | None, known_min: int) -> dict:
    """One bar: ledger lines grouped into rent, fees and travel, sized by their known parts."""
    sums = {key: [0, False] for key, _ in _BAR_GROUPS}
    for line in lines:
        entry = sums[_group(line.category)]
        if line.amount_idr is None:
            entry[1] = True
        else:
            entry[0] += line.amount_idr
    whole = sum(entry[0] for entry in sums.values()) or 1
    segments, x = [], 0.0
    for key, label in _BAR_GROUPS:
        amount, open_ = sums[key]
        width = round(1000 * amount / whole, 2)
        segments.append({'key': key, 'label': label, 'amount': amount, 'open': open_, 'x': x, 'width': width})
        x = round(x + width, 2)
    return {'title': title, 'total': total, 'known_min': known_min, 'segments': segments}


def breakdown(item: Assessment) -> list[dict]:
    first = item.months[0]
    ordinary_total = item.recurring_idr
    return [
        _column('Bulan pertama', first.lines, first.expense_idr, first.expense_known_min_idr),
        _column('Bulan biasa', item.ordinary_lines, ordinary_total, item.recurring_known_min_idr),
        _column(f'Total {item.stay_months} bulan', (line for month in item.months for line in month.lines),
                item.horizon_total_idr, item.horizon_known_min_idr),
    ]


def promo_notes(offer: OfferBundle) -> list[str]:
    notes = []
    for charge in offer.offer.charges:
        if charge.category != 'promo_rent':
            continue
        until = ('lama promo belum diketahui' if charge.to_month is None
                 else f'berakhir setelah bulan ke-{charge.to_month}')
        notes.append(f'Sewa promo {rupiah(charge.amount_idr)} mulai bulan ke-{charge.from_month}; {until}.')
    return notes


def line_views(lines: Sequence[LedgerLine], assumptions: dict[str, Assumption]) -> list[dict]:
    return [{
        'category': line.category, 'label': CATEGORIES.get(line.category, line.category), 'amount': line.amount_idr,
        'status': EVIDENCE_STATUS[line.status.value], 'claims': line.claim_ids,
        'assumptions': [plain(assumptions[i].note or 'penyewa') for i in line.assumption_ids if i in assumptions],
    } for line in lines]


def editable_costs(item: Assessment, scenario: Scenario) -> list[dict]:
    """Monthly costs the renter may set: unresolved ones and ones already assumed."""
    mine = {a.key: a for a in scenario.assumptions
            if a.offer_id == item.offer_id and a.field == 'charge.amount_idr'}
    found = {}
    for line in item.ordinary_lines:
        if line.category in ('rent', 'travel'):
            continue
        if line.amount_idr is None or line.category in mine:
            current = mine.get(line.category)
            found[line.category] = {
                'category': line.category, 'label': CATEGORIES.get(line.category, line.category),
                'value': current.value if current else None,
            }
    return list(found.values())


# --- Screen 3 -------------------------------------------------------------

DAYS = range(32)
_DASHES = ('', '10 5', '3 4', '12 4 3 4')


def _order_text(point) -> str:
    parts = []
    if point.eligible:
        parts.append('urutan sesuai: ' + ', '.join(point.eligible))
    else:
        parts.append('belum ada yang sesuai')
    if point.unranked:
        parts.append('belum terurut: ' + ', '.join(point.unranked))
    if point.review:
        parts.append('perlu dicek: ' + ', '.join(point.review))
    if point.excluded:
        parts.append('tidak sesuai: ' + ', '.join(point.excluded))
    return '; '.join(parts)


def rank_segments(points) -> list[str]:
    """Runs of attendance with the same order, as sentences."""
    segments: list[list] = []
    for point in points:
        text = _order_text(point)
        if segments and segments[-1][2] == text:
            segments[-1][1] = point.office_days_per_month
        else:
            segments.append([point.office_days_per_month, point.office_days_per_month, text])
    return [f'{first} hari: {text}.' if first == last else f'{first}–{last} hari: {text}.'
            for first, last, text in segments]


def _ties(offers: Sequence[OfferBundle], scenario: Scenario, objective: Objective) -> list[dict]:
    varied = replace(scenario, objective=objective)
    found = []
    for left, right in combinations(offers, 2):
        tie = attendance_tie(left, right, varied)
        if tie.kind == TieKind.CROSSING and tie.in_range:
            found.append({'days': tie.days, 'label': days_text(tie.days), 'left': left.offer_id,
                          'right': right.offer_id, 'below': tie.cheaper_below, 'above': tie.cheaper_above})
    return found


def changes(offers: Sequence[OfferBundle], scenario: Scenario, result: ComparisonResult) -> dict:
    by_id = {o.offer_id: o for o in offers}
    excluded = {a.offer_id for a in result.excluded}
    open_offers = [o for o in offers if o.offer_id not in excluded]
    points = sensitivity_grid(offers, scenario, office_days=DAYS) if offers else ()
    thresholds = []
    for item in result.review:
        if item.budget_threshold_text:
            thresholds.append(item.budget_threshold_text + f' (kamar {item.offer_id})')
        if item.recurring_idr is None:
            for other in assessments(result):
                if other.offer_id != item.offer_id and other.recurring_idr is not None \
                        and other.status != AssessmentStatus.EXCLUDED:
                    found = unknown_cost_threshold(by_id[item.offer_id], scenario, against=by_id[other.offer_id])
                    if found:
                        thresholds.append(found.text)
    ties = _ties(open_offers, scenario, Objective.RECURRING)
    return {
        'points': points,
        'ids': [o.offer_id for o in offers],
        'segments': rank_segments(points),
        'ties': ties,
        'average_ties': _ties(open_offers, scenario, Objective.HORIZON_AVERAGE),
        'thresholds': thresholds,
        'chart': chart(points, [o.offer_id for o in offers], ties, scenario.office_days_per_month),
    }


def chart(points, ids: Sequence[str], ties: Sequence[dict], selected: int) -> dict | None:
    """Positions on a 460 by 320 drawing: office days across, ordinary monthly cost up."""
    values = [v for p in points for v in p.recurring_idr.values() if v is not None]
    if not values:
        return None
    low, high = min(values), max(values)
    pad = max((high - low) // 10, 50_000)
    low, high = max(low - pad, 0), high + pad
    left, right, top, bottom = 62, 424, 34, 270

    def x(days: float) -> float:
        return round(left + (right - left) * days / DAYS[-1], 1)

    def y(value: float) -> float:
        return round(bottom - (bottom - top) * (value - low) / (high - low), 1)

    series, labels = [], []
    for index, offer_id in enumerate(ids):
        known = [(p.office_days_per_month, p.recurring_idr[offer_id]) for p in points
                 if p.recurring_idr[offer_id] is not None]
        if not known:
            continue
        series.append({'id': offer_id, 'style': index % 4, 'dash': _DASHES[index % 4],
                       'points': ' '.join(f'{x(d)},{y(v)}' for d, v in known)})
        labels.append([y(known[-1][1]), offer_id])
    labels.sort()
    for previous, label in zip(labels, labels[1:]):
        label[0] = max(label[0], previous[0] + 16)
    return {
        'series': series, 'labels': [{'y': py, 'id': i} for py, i in labels], 'label_x': right + 6,
        'left': left, 'right': right, 'top': top, 'bottom': bottom,
        'selected_x': x(selected),
        'xticks': [{'x': x(d), 'label': d} for d in (0, 5, 10, 15, 20, 25, 30)],
        'yticks': [{'y': y(v), 'label': f'{v / 1_000_000:.2f}'.replace('.', ',')}
                   for v in (low + (high - low) * i // 4 for i in range(5))],
        'marks': [{'x': x(float(t['days'])), 'label': f'Impas {t["label"]} hari', 'row': i}
                  for i, t in enumerate(ties)],
    }


# --- Screen 4 -------------------------------------------------------------

def _value(claim: Claim) -> str:
    value = claim.normalized_value
    if value is None:
        return 'Belum diketahui'
    if claim.unit.startswith('idr'):
        text = format_idr(value)
    elif isinstance(value, bool):
        text = 'ya' if value else 'tidak'
    elif claim.field == 'facility':
        text = FACILITIES.get(str(value), str(value))
    else:
        text = _VALUES.get(str(value), str(value))
    unit = {'months': ' bulan', 'minutes': ' menit', 'kwh': ' kWh', 'idr_per_month': '/bulan',
            'idr_per_year': '/tahun', 'idr_per_day': '/hari', 'idr_per_roundtrip': '/pulang-pergi',
            'rent_multiple': ' kali sewa'}.get(claim.unit.value, '')
    return text + unit


def _segments(text: str, spans: Sequence[tuple[int, int, str]]) -> list[dict]:
    """Split ``text`` at cited spans. Overlapping spans share one highlighted piece."""
    merged: list[list] = []
    for start, end, claim_id in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
            merged[-1][2].append(claim_id)
        else:
            merged.append([start, end, [claim_id]])
    pieces, at = [], 0
    for start, end, ids in merged:
        pieces.append({'text': text[at:start], 'claims': []})
        pieces.append({'text': text[start:end], 'claims': ids})
        at = end
    pieces.append({'text': text[at:], 'claims': []})
    return [p for p in pieces if p['text']]


def evidence(offer: OfferBundle, item: Assessment, scenario: Scenario) -> dict:
    observed = {o.observation_id: o.observed_at for o in offer.observations}
    claims = reconcile(offer.claims)
    texts = [{
        'segments': _segments(t.text, [(c.evidence_ref.start, c.evidence_ref.end, c.claim_id) for c in offer.claims
                                       if c.evidence_ref.text_id == t.text_id]),
        'observed': when(observed[t.observation_id]),
    } for t in offer.texts]
    views = []
    for claim in claims:
        ref = claim.evidence_ref
        if ref.kind == EvidenceKind.TEXT_SPAN:
            source, quote = 'Teks iklan', ref.quote
        else:
            source = f'{ref.document} {ref.pointer or f"baris {ref.row}, kolom {ref.column}"}'
            quote = None
        views.append({
            'id': claim.claim_id, 'field': FIELDS.get(claim.field.value, claim.field.value), 'value': _value(claim),
            'quote': quote, 'source': source, 'observed': when(observed[claim.observation_id]),
            'method': METHODS[claim.method.value], 'status': EVIDENCE_STATUS[claim.status.value],
            'conflict': claim.status == 'conflicting', 'confidence': claim.confidence,
        })
    questions = []
    if item.next_question:
        questions.append(item.next_question)
    for cost in item.unknown_costs:
        label = CATEGORIES.get(cost.category, cost.category).lower()
        if item.next_question is None or item.next_question.item != cost.category:
            questions.append({'action': f'Tanyakan {label}',
                              'question': f'Untuk kamar tipe ini, berapa {label}?'})
    return {
        'texts': texts, 'claims': views, 'questions': questions,
        'assumptions': [assumption_text(a) for a in scenario.assumptions if a.offer_id == item.offer_id],
    }


def assumption_text(assumption: Assumption) -> str:
    if assumption.field == 'charge.amount_idr':
        what = f'{CATEGORIES.get(assumption.key, assumption.key)} {format_idr(assumption.value)} per bulan'
    else:
        what = f'{assumption.field.value}: {assumption.value}'
    return f'{what} — {plain(assumption.note or "perkiraan penyewa")}'
