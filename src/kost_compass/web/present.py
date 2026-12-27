"""Indonesian view data for the templates.

Every amount, gate, order and threshold comes from ``kost_compass.decision``. This module
only labels, formats, groups ledger lines for display and places marks on a drawing.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from itertools import combinations, pairwise
from math import ceil, floor

from markupsafe import Markup, escape

from ..contracts import (
    Assessment, AssessmentStatus, Assumption, Claim, ComparisonResult, EvidenceKind, LedgerLine, Objective,
    OfferBundle, Scenario, TieKind, format_idr,
)
from ..decision import attendance_tie, compare_offers, sensitivity_grid, unknown_cost_threshold
from ..evidence.reconcile import reconcile
from ..ingest.listings import SOURCES

WIB = timezone(timedelta(hours=7), 'WIB')

STATUS = {'eligible': 'Sesuai', 'review': 'Perlu dicek', 'excluded': 'Tidak sesuai', 'unranked': 'Sesuai'}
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
_BAR_GROUPS = (('sewa', 'Sewa'), ('biaya', 'Listrik dan lainnya'), ('jalan', 'Perjalanan'))
ORIGINS = {
    'observed': 'Tercatat', 'assumed': 'Perkiraan', 'calculated': 'Dihitung', 'unknown': 'Belum diketahui',
}
# Page parameters and scenario keys, as the form names them.
_INPUTS = {
    'anggaran': 'Anggaran bulanan', 'recurring_budget_idr': 'Anggaran bulanan',
    'uang_awal': 'Uang tunai saat masuk', 'move_in_limit_idr': 'Uang tunai saat masuk',
    'bulan': 'Lama tinggal', 'stay_months': 'Lama tinggal',
    'hari': 'Hari bepergian', 'office_days_per_month': 'Hari bepergian',
    'menit': 'Batas pulang-pergi', 'max_roundtrip_minutes': 'Batas pulang-pergi',
    'kontrak': 'Batas lama kontrak', 'max_commitment_months': 'Batas lama kontrak',
    'umur': 'Umur data paling lama', 'max_evidence_age_days': 'Umur data paling lama',
    'moda': 'Cara bepergian', 'mode': 'Cara bepergian', 'tujuan': 'Urutan', 'objective': 'Urutan',
    'wajib': 'Fasilitas wajib', 'must_have': 'Fasilitas wajib',
}
_NUMBERS = re.compile(r'Rp\d+(?:\.\d{3})*(?:/[\w-]+)?|\b\d+ menit\b')


def rupiah(amount: int | None) -> str:
    return 'Belum diketahui' if amount is None else format_idr(amount)


def grouped(amount: int | None) -> str:
    """The value of a money input: ``2.700.000``, which the page parameters accept."""
    return '' if amount is None else format_idr(amount).removeprefix('Rp')


def figures(text: object) -> Markup:
    """Set the amounts and minutes inside a sentence in the figure typeface."""
    return Markup(_NUMBERS.sub(lambda m: f'<span class="n">{m[0]}</span>', str(escape(text))))


def input_label(path: str) -> str:
    if path.startswith('u.'):
        _, category, offer_id = (*path.split('.', 2), '', '')[:3]
        return f'Perkiraan {CATEGORIES.get(category, category).lower()} kamar {offer_id}'
    return _INPUTS.get(path.rpartition('.')[2], path)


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


def _percent(part: float, whole: float) -> str:
    return f'{float(100 * part / whole):.2f}%'  # Python 3.11 cannot format a Fraction


def _meter(item: Assessment, scale: int, budget: int | None) -> dict:
    """The monthly cost against the budget. ``room`` is what an unknown cost may still take."""
    known = item.recurring_known_min_idr
    room = item.budget_threshold_idr
    return {
        'known': _percent(known, scale), 'room': _percent(room, scale) if room else None,
        'budget': _percent(budget, scale) if budget is not None else None,
    }


def leaders(offers: Sequence[OfferBundle], scenario: Scenario) -> frozenset[str]:
    """Every offer that ranks first at some number of office days.

    Cost is a straight line in office days, so both ends give it for every day. Only the budget
    depends on the day, and the cheapest offer is the last one a budget removes.
    """
    ends = []
    for days in (DAYS[0], DAYS[-1]):
        varied = replace(scenario, office_days_per_month=days, office_days_by_month=None, recurring_budget_idr=None)
        ends.append({a.offer_id: _objective(a, scenario) for a in compare_offers(offers, varied).eligible})
    lines = [(i, low, ends[1][i]) for i, low in ends[0].items() if ends[1].get(i) is not None and low is not None]
    if not lines:
        return frozenset()
    last = DAYS[-1]
    found = set()
    for day in DAYS:
        at = {i: low * (last - day) + high * day for i, low, high in lines}
        best = min(at.values())
        found.update([i for i, value in at.items() if value == best][:FEW])  # the engine breaks ties
    return frozenset(found)


def _objective(item: Assessment, scenario: Scenario) -> int | None:
    if scenario.objective == Objective.RECURRING:
        return item.recurring_idr
    if scenario.objective == Objective.HORIZON_AVERAGE:
        return None if item.horizon_total_idr is None else item.horizon_total_idr + (item.beyond_stay_idr or 0)
    return item.commute.roundtrip_minutes


FEW = 8  # up to this many offers, every page shows all of them


def shortlist(offers: Sequence[OfferBundle], result: ComparisonResult, first: frozenset[str],
              extra: int = 4) -> tuple[OfferBundle, ...]:
    """The offers worth drawing: every leader and the next few now. A line per offer is readable for a handful."""
    if len(offers) <= FEW:
        return tuple(offers)
    order = [a.offer_id for a in assessments(result) if a.offer_id not in first]
    keep = first | set(order[:extra])
    return tuple(o for o in offers if o.offer_id in keep)


def sources(offer: OfferBundle) -> list[dict]:
    """Where the ad can be opened."""
    return [{'name': SOURCES.get(o.source_id, o.source_id), 'url': o.canonical_url}
            for o in offer.observations if o.canonical_url and o.canonical_url.startswith('https://')]


def rows(result: ComparisonResult, offers: dict[str, OfferBundle], scenario: Scenario,
         only: Sequence[Assessment] | None = None) -> list[dict]:
    budget = scenario.recurring_budget_idr
    everyone = assessments(result)
    real = result.data_kind == 'real'
    scale = max([a.recurring_known_min_idr for a in everyone] + [budget or 0, 1])
    leader = result.eligible[0].offer_id if result.eligible else None
    built = []
    wanted = None if only is None else {a.offer_id for a in only}
    for rank, item in enumerate(everyone, 1):
        if wanted is not None and item.offer_id not in wanted:
            continue
        offer = offers[item.offer_id]
        room = offer.room_type
        rent = next((c for c in offer.offer.charges if c.category == 'rent'), None)
        observed = current_observation(offer).observed_at
        limit = None
        if item.budget_threshold_text:
            amount = format_idr(item.budget_threshold_idr) + '/bulan'
            rival = (unknown_cost_threshold(offer, scenario, against=offers[leader])
                     if leader and scenario.objective == Objective.RECURRING else None)
            limit = {'label': item.budget_threshold_text.removesuffix(amount), 'amount': amount,
                     'rival': rival.text if rival else None}
        main = reason(item)
        built.append({
            'id': item.offer_id, 'rank': rank, 'a': item, 'name': offer_name(offer),
            'area': offer.property.area if offer.property else None, 'sources': sources(offer),
            'room': plain(room.room_label) if room else 'Kamar belum dipastikan',
            'status': 'review' if real and item in result.unranked else item.status.value, 'rent': rent.amount_idr if rent else None,
            'rent_interval': bool(rent) and rent.cadence == 'per_interval',
            'observed': when(observed), 'observed_sort': int(observed.timestamp()),
            'reason': main, 'missing': missing_items(item), 'limit': limit, 'leads': item.offer_id == leader,
            'notes': [n.message for n in (*item.reasons, *item.flags) if n.message != main],
            'meter': _meter(item, scale, budget), 'editable': editable_costs(item, scenario),
        })
    return built


def verdict(result: ComparisonResult, scenario: Scenario) -> dict:
    """The answer in one line: the first offer and its lead over the second."""
    if not result.eligible:
        return {'kind': 'none' if assessments(result) else 'empty'}
    first, *others = result.eligible
    if not others:
        return {'kind': 'only', 'first': first}
    second = others[0]
    if scenario.objective == Objective.RECURRING:
        lead, unit = second.recurring_idr - first.recurring_idr, 'per bulan'
    elif scenario.objective == Objective.HORIZON_AVERAGE:
        lead = (second.horizon_total_idr + second.beyond_stay_idr) - (first.horizon_total_idr + first.beyond_stay_idr)
        unit = f'selama {scenario.stay_months} bulan'
    else:
        lead = second.commute.roundtrip_minutes - first.commute.roundtrip_minutes
        unit = 'pulang-pergi'
    return {'kind': 'lead' if lead else 'tie', 'first': first, 'second': second, 'lead': lead, 'unit': unit,
            'faster': scenario.objective == Objective.FASTEST_COMMUTE}


def pareto(result: ComparisonResult) -> list[str]:
    return [f'{d.offer_id} kalah dari {d.by_offer_id}: {d.by_offer_id} menghemat {format_idr(d.saves_idr)} '
            f'selama masa tinggal dan {d.saves_minutes} menit per hari bepergian.' for d in result.dominated]


def locations(result: ComparisonResult, offers: dict[str, OfferBundle],
              only: Sequence[Assessment] | None = None) -> dict:
    """Table rows for every offer and, for those with coordinates, a schematic position."""
    table, placed = [], []
    for item in assessments(result) if only is None else only:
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


def _column(title: str, lines: Iterable[LedgerLine], total: int | None, known_min: int,
            ordinary: bool = False) -> dict:
    """One bar: ledger lines grouped into rent, fees and travel, sized by their known parts."""
    sums = {key: [0, False] for key, _ in _BAR_GROUPS}
    for line in lines:
        entry = sums[_group(line.category)]
        if line.amount_idr is None:
            entry[1] = True
        else:
            entry[0] += line.amount_idr
    whole = sum(entry[0] for entry in sums.values()) or 1
    segments, before = [], 0
    for key, label in _BAR_GROUPS:
        amount, open_ = sums[key]
        segments.append({'key': key, 'label': label, 'amount': amount, 'open': open_,
                         'x': _percent(before, whole), 'width': _percent(amount, whole)})
        before += amount
    return {'title': title, 'total': total, 'known_min': known_min, 'segments': segments, 'ordinary': ordinary}


def breakdown(item: Assessment, travels: bool = True) -> list[dict]:
    first = item.months[0]
    ordinary_total = item.recurring_idr
    columns = [
        _column('Bulan pertama', first.lines, first.expense_idr, first.expense_known_min_idr),
        _column('Bulan biasa', item.ordinary_lines, ordinary_total, item.recurring_known_min_idr, ordinary=True),
        _column(f'Total {item.stay_months} bulan', (line for month in item.months for line in month.lines),
                item.horizon_total_idr, item.horizon_known_min_idr),
    ]
    if not travels:
        for column in columns:
            column['segments'] = [s for s in column['segments'] if s['key'] != 'jalan']
    return columns


def promo_notes(offer: OfferBundle) -> list[str]:
    notes = []
    for charge in offer.offer.charges:
        if charge.category != 'promo_rent':
            continue
        until = ('lama promo belum diketahui' if charge.to_month is None
                 else f'berakhir setelah bulan ke-{charge.to_month}')
        notes.append(f'Sewa promo {rupiah(charge.amount_idr)} mulai bulan ke-{charge.from_month}; {until}.')
    return notes


def _origin(line: LedgerLine) -> str:
    if line.amount_idr is None:
        return 'unknown'
    if line.assumption_ids:
        return 'assumed'
    return 'calculated' if line.category == 'travel' else 'observed'


def _trips(line: LedgerLine, scenario: Scenario, fare: int | None) -> str | None:
    """Days times fare, only where that product is the whole amount (no travel pass)."""
    days = scenario.office_days_per_month
    if line.category != 'travel' or fare is None or line.amount_idr != days * fare:
        return None
    return f'{days} hari × {format_idr(fare)}'


def line_views(lines: Sequence[LedgerLine], scenario: Scenario, fare: int | None = None) -> list[dict]:
    assumptions = {a.assumption_id: a for a in scenario.assumptions}
    return [{
        'category': line.category, 'label': CATEGORIES.get(line.category, line.category), 'amount': line.amount_idr,
        'origin': _origin(line), 'conflict': line.status == 'conflicting', 'claims': line.claim_ids,
        'formula': _trips(line, scenario, fare),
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
_WINNER = {Objective.RECURRING: 'termurah', Objective.HORIZON_AVERAGE: 'termurah',
           Objective.FASTEST_COMMUTE: 'tercepat'}


def rank_segments(points, selected: int) -> list[dict]:
    """Runs of attendance with the same groups and order."""
    segments: list[dict] = []
    for point in points:
        day = point.office_days_per_month
        groups = {'eligible': point.eligible, 'unranked': point.unranked, 'review': point.review,
                  'excluded': point.excluded}
        if segments and segments[-1]['groups'] == groups:
            segments[-1]['last'] = day
        else:
            segments.append({'first': day, 'last': day, 'groups': groups})
    for segment in segments:
        segment['current'] = segment['first'] <= selected <= segment['last']
    return segments


def _lead_runs(leaders: Sequence[str | None], ties: Sequence[dict]) -> list[dict]:
    """Runs of office days with the same leader. An exact tie between neighbours is their boundary."""
    runs: list[dict] = []
    for day, leader in enumerate(leaders):
        if runs and runs[-1]['id'] == leader:
            runs[-1]['last'] = day
        else:
            runs.append({'id': leader, 'first': day, 'last': day, 'start': day, 'end': DAYS[-1], 'tie': None})
    for left, right in pairwise(runs):
        left['tie'] = next((t for t in ties if {t['left'], t['right']} == {left['id'], right['id']}
                            and left['last'] <= t['days'] <= right['first']), None)
        left['end'] = right['start'] = left['tie']['days'] if left['tie'] else right['first']
    return runs


def _open_offers(offers: Sequence[OfferBundle], points) -> list[OfferBundle]:
    """Offers that are not excluded at every number of office days."""
    return [o for o in offers if any(o.offer_id not in p.excluded for p in points)]


def short_id(offer_id: str) -> str:
    """A badge-sized code: ``pinhome:3107918`` is P7918. The name beside it says which room."""
    source, found, key = offer_id.partition(':')
    if not found:
        return offer_id
    return source[0].upper() + (key[-4:] if key.isdecimal() else hashlib.sha256(key.encode()).hexdigest()[:4])


def _strip(points, ties: Sequence[dict], scenario: Scenario) -> list[dict]:
    """The slider's track: which offer leads at each number of office days."""
    selected, last = scenario.office_days_per_month, DAYS[-1]
    strip = []
    for run in _lead_runs([p.eligible[0] if p.eligible else None for p in points], ties):
        share = (run['end'] - run['start']) / last
        word = _WINNER[scenario.objective] if run['id'] else 'yang sesuai'
        name = short_id(run['id']) if run['id'] else 'Tidak ada'
        strip.append({
            'x': _percent(run['start'], last), 'width': _percent(run['end'] - run['start'], last),
            'label': f'{name} {word}' if share > 0.3 else (name if run['id'] else '–') if share > 0.05 else '',
            'active': run['first'] <= selected <= run['last'], 'empty': run['id'] is None,
            'text': f'{run["first"]} sampai {run["last"]} hari: {name} {word}',
        })
    return strip


def attendance(offers: Sequence[OfferBundle], scenario: Scenario) -> list[dict]:
    if not offers:
        return []
    points = sensitivity_grid(offers, scenario, office_days=DAYS)
    ties = [] if scenario.objective == Objective.FASTEST_COMMUTE else _ties(
        _open_offers(offers, points), scenario, scenario.objective)
    return _strip(points, ties, scenario)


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
    points = sensitivity_grid(offers, scenario, office_days=DAYS) if offers else ()
    open_offers = _open_offers(offers, points)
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
    average_ties = _ties(open_offers, scenario, Objective.HORIZON_AVERAGE)
    strip_ties = {Objective.RECURRING: ties, Objective.HORIZON_AVERAGE: average_ties}.get(scenario.objective, [])
    costs = {o.offer_id: [p.recurring_idr[o.offer_id] for p in points] for o in offers}
    open_costs = _known_minimums([o for o in offers if None in costs[o.offer_id]], scenario)
    runs = _lead_runs([_cheapest(p) for p in points], ties)
    return {
        'points': points,
        'ids': [o.offer_id for o in offers],
        'segments': rank_segments(points, scenario.office_days_per_month),
        'ties': ties,
        'average_ties': average_ties,
        'thresholds': thresholds,
        'strip': _strip(points, strip_ties, scenario),
        'runs': runs,
        'minimums': list(open_costs),
        'charts': [c for size in _CHART_SIZES
                   if (c := chart(size, costs, open_costs, runs, ties, scenario))],
    }


def _cheapest(point) -> str | None:
    """The eligible offer with the lowest known monthly cost; the comparison order breaks a tie."""
    known = [i for i in point.eligible if point.recurring_idr[i] is not None]
    return min(known, key=point.recurring_idr.__getitem__, default=None)


def _known_minimums(offers: Sequence[OfferBundle], scenario: Scenario) -> dict[str, list[int]]:
    """Monthly cost without the unknown part, for offers that have one."""
    found: dict[str, list[int]] = {o.offer_id: [] for o in offers}
    if offers:
        for days in DAYS:
            varied = replace(scenario, office_days_per_month=days, office_days_by_month=None)
            for item in assessments(compare_offers(offers, varied)):
                found[item.offer_id].append(item.recurring_known_min_idr)
    return found


# name, width, height, left and right margin
_CHART_SIZES = (('wide', 736, 424, 66, 72), ('narrow', 328, 340, 54, 56))
_STEPS = tuple(n * 10 ** e for e in range(3, 9) for n in (1, 2, 5))


def _million(value: int) -> str:
    return f'{value / 1_000_000:.2f}'.rstrip('0').rstrip('.').replace('.', ',')


def _spread(labels: Iterable[tuple[float, str, bool]]) -> list[dict]:
    """Line names from top to bottom, moved down where they would overlap."""
    placed: list[dict] = []
    for y, offer_id, minimum in sorted(labels):
        placed.append({'y': max(y, placed[-1]['y'] + 18) if placed else y, 'id': offer_id, 'minimum': minimum})
    return placed


def chart(size: tuple, costs: dict[str, list[int | None]], minimums: dict[str, list[int]], runs: Sequence[dict],
          ties: Sequence[dict], scenario: Scenario) -> dict | None:
    """Positions on one drawing: office days across, ordinary monthly cost up."""
    name, width, height, left, margin = size
    complete = {i: line for i, line in costs.items() if None not in line}
    if not complete:
        return None
    values = [v for line in (*complete.values(), *minimums.values()) for v in line]
    low, high = min(values), max(values)
    pad = max((high - low) // 12, 25_000)
    low, high = max(low - pad, 0), high + pad
    right, top, bottom = width - margin, 56, height - 48
    selected, budget = scenario.office_days_per_month, scenario.recurring_budget_idr

    def x(days: float | Fraction) -> float:
        return round(left + (right - left) * float(days) / DAYS[-1], 1)

    def y(value: float | Fraction) -> float:
        return round(bottom - (bottom - top) * float(value - low) / (high - low), 1)

    def at(line: Sequence[int], days: int | Fraction) -> Fraction:
        """The line's cost at an exact, possibly fractional, number of days."""
        before, after = line[floor(days)], line[ceil(days)]
        return before + (after - before) * (Fraction(days) - floor(days))

    def path(line: Sequence[int], start: int | Fraction, end: int | Fraction) -> str:
        days = [start, *(d for d in DAYS if start < d < end), end]
        return ' '.join(f'{x(d)},{y(at(line, d))}' for d in days)

    ends = [(y(line[-1]), offer_id, False) for offer_id, line in complete.items()]
    ends += [(y(line[-1]), offer_id, True) for offer_id, line in minimums.items()]

    leader = next((r['id'] for r in runs if r['first'] <= selected <= r['last']), None)
    dots = sorted(({'x': x(selected), 'y': y(line[selected]), 'text': format_idr(line[selected]), 'label': None,
                    'leads': offer_id == leader} for offer_id, line in complete.items()), key=lambda d: d['y'])
    if name == 'wide':
        # Only the outer values have free space: above left of the highest, below right of the lowest.
        # A phone has no room; the order above the chart shows the same amounts.
        left_side = selected > 5
        for dot, before, offset in ((dots[-1], selected > 26, 24), (dots[0], left_side, -12 if left_side else -20)):
            dot['label'] = {'x': dot['x'] + (-10 if before else 10), 'y': dot['y'] + offset, 'before': before}
    turning = {id(r['tie']) for r in runs if r['tie']}
    # Several full labels would overlap on a phone; the sentences below the chart have the exact days.
    impas = 'Impas {} hari' if name == 'wide' or len(turning) == 1 else '{}'
    step = next(s for s in _STEPS if (high - low) / s <= 6)
    return {
        'name': name, 'width': width, 'height': height,
        'left': left, 'right': right, 'top': top, 'bottom': bottom,
        'series': [path(line, 0, DAYS[-1]) for line in complete.values()],
        'minimums': [path(line, 0, DAYS[-1]) for line in minimums.values()],
        'leads': [path(complete[r['id']], r['start'], r['end']) for r in runs if r['id'] in complete],
        'areas': [{'x': round((x(r['start']) + x(r['end'])) / 2, 1), 'active': r['first'] <= selected <= r['last'],
                   'label': f'{short_id(r["id"])} termurah' if x(r['end']) - x(r['start']) > 80 else short_id(r['id'])}
                  for r in runs if r['id'] and x(r['end']) - x(r['start']) > 16],
        # Names at both ends, so a crossing reads as two lines. The left ones sit between the scale and the plot.
        'starts': _spread((y(line[0]), offer_id, False) for offer_id, line in complete.items()),
        'start_x': left - 8, 'tick_x': left - 26,
        'labels': _spread(ends), 'label_x': right + 12,
        'selected': selected, 'selected_x': x(selected), 'dots': dots,
        'xticks': [{'x': x(d), 'label': d} for d in range(0, 31, 5) if abs(d - selected) > 1],
        'yticks': [{'y': y(v), 'label': _million(v)} for v in range(ceil(low / step) * step, high + 1, step)],
        'budget': {'y': y(budget), 'amount': format_idr(budget) if name == 'wide' else ''}
        if budget is not None and low < budget < high else None,
        'marks': [{'x': x(t['days']), 'y': y(at(complete[t['left']], t['days'])), 'turning': id(t) in turning,
                   'label': impas.format(t['label'] if name == 'wide' else t['label'].split()[0]),
                   'flip': x(t['days']) > (left + right) / 2}
                  for t in ties if t['left'] in complete],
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
    facilities = {claim_id: FACILITIES[fact.facility.value]
                  for fact in (offer.room_type.facilities if offer.room_type else ()) for claim_id in fact.claim_ids}
    views = {}
    # Every facility shares one claim field, so each is its own subject here: a kitchen cannot contradict a bathroom.
    separate = [replace(c, subject_id=f'{c.subject_id}/{facilities[c.claim_id]}') if c.claim_id in facilities else c
                for c in offer.claims]
    for claim in reconcile(separate):
        ref = claim.evidence_ref
        if ref.kind == EvidenceKind.TEXT_SPAN:
            source, quote = 'teks iklan', ref.quote
        else:
            source = f'{ref.document} {ref.pointer or f"baris {ref.row}, kolom {ref.column}"}'
            quote = None
        views[claim.claim_id] = {
            'id': claim.claim_id, 'value': _value(claim),
            'field': facilities.get(claim.claim_id) or FIELDS.get(claim.field.value, claim.field.value),
            'quote': quote, 'source': source, 'observed': when(observed[claim.observation_id]),
            'method': METHODS[claim.method.value], 'status': EVIDENCE_STATUS[claim.status.value],
            'conflict': claim.status == 'conflicting', 'confidence': claim.confidence,
        }
    texts, cited = [], set()
    for text in offer.texts:
        pieces = _segments(text.text, [(c.evidence_ref.start, c.evidence_ref.end, c.claim_id) for c in offer.claims
                                       if c.evidence_ref.text_id == text.text_id])
        cites = [p for p in pieces if p['claims']]
        for number, piece in enumerate(cites, 1):
            piece['number'] = number
            cited.update(piece['claims'])
            piece['claims'] = [views[i] for i in piece['claims']]
        texts.append({'pieces': pieces, 'cites': cites, 'observed': when(observed[text.observation_id])})
    questions = []
    if item.next_question:
        questions.append(item.next_question)
    for cost in item.unknown_costs:
        label = CATEGORIES.get(cost.category, cost.category).lower()
        if item.next_question is None or item.next_question.item != cost.category:
            questions.append({'action': f'Tanyakan {label}',
                              'question': f'Untuk kamar tipe ini, berapa {label}?'})
    return {
        'texts': texts, 'others': [v for i, v in views.items() if i not in cited], 'questions': questions,
        'assumptions': [assumption_text(a) for a in scenario.assumptions if a.offer_id == item.offer_id],
    }


def assumption_text(assumption: Assumption) -> str:
    if assumption.field == 'charge.amount_idr':
        what = f'{CATEGORIES.get(assumption.key, assumption.key)} {format_idr(assumption.value)} per bulan'
    else:
        what = f'{assumption.field.value}: {assumption.value}'
    return f'{what}. {plain(assumption.note or "Perkiraan penyewa")}'
