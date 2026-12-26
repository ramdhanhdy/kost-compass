"""Indonesian display text for reasons, thresholds and the next question to ask."""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from ..contracts import (
    Assumption, AssumptionField, EvidenceStatus, Facility, GateName, NextQuestion, Reason, ReasonCode, format_idr,
)
from .ledger import TRAVEL, Cause, Line

# Short name for thresholds, full name for sentences.
_COSTS = {
    'rent': ('sewa', 'harga sewa'),
    'promo_rent': ('sewa promo', 'harga promo'),
    'deposit': ('deposit', 'jumlah deposit'),
    'electricity': ('listrik', 'biaya listrik'),
    'water': ('air', 'biaya air'),
    'internet': ('internet', 'biaya internet'),
    'parking': ('parkir', 'biaya parkir'),
    'service': ('layanan', 'biaya layanan'),
    'setup_fee': ('biaya awal', 'biaya awal'),
    'other': ('biaya lain', 'biaya lain'),
    TRAVEL: ('perjalanan', 'biaya perjalanan'),
}

FACILITIES = {
    Facility.PRIVATE_BATHROOM: 'kamar mandi dalam',
    Facility.AIR_CONDITIONING: 'AC',
    Facility.INTERNET: 'internet',
    Facility.FURNISHED: 'perabot',
    Facility.PARKING_MOTORCYCLE: 'parkir motor',
    Facility.PARKING_CAR: 'parkir mobil',
    Facility.KITCHEN: 'dapur',
    Facility.LAUNDRY: 'laundry',
    Facility.ACCESS_24H: 'akses 24 jam',
}

_AMOUNT_QUESTIONS = {
    'rent': 'Untuk kamar tipe ini, berapa harga sewa normal per bulan?',
    'promo_rent': 'Berapa harga promo per bulan dan berlaku berapa bulan?',
    'deposit': 'Untuk kamar tipe ini, berapa depositnya dan apakah dikembalikan penuh?',
    'electricity': 'Untuk kamar tipe ini, berapa rata-rata biaya listrik per bulan dan apakah ada biaya minimum?',
    'setup_fee': 'Apakah ada biaya awal yang dibayar sekali, dan berapa jumlahnya?',
    'other': 'Apakah ada biaya lain di luar sewa dan listrik, dan berapa jumlahnya?',
    TRAVEL: 'Berapa ongkos berangkat dan ongkos pulang untuk satu hari bepergian?',
}

# cause: (reason code or None for the default, message, action, question)
_CAUSES: dict[Cause, tuple[ReasonCode | None, str, str, str]] = {
    Cause.PROMO_ELIGIBILITY: (
        ReasonCode.PROMO_ELIGIBILITY_UNKNOWN, 'Belum pasti apakah harga promo berlaku untuk Anda',
        'Tanyakan syarat promo', 'Apa syarat harga promo dan apakah berlaku untuk saya?'),
    Cause.PROMO_LENGTH: (
        ReasonCode.PROMO_ELIGIBILITY_UNKNOWN, 'Lama harga promo belum diketahui',
        'Tanyakan lama promo', 'Harga promo berlaku untuk berapa bulan?'),
    Cause.INTERVAL: (
        None, 'Periode pembayaran sewa belum diketahui',
        'Tanyakan periode pembayaran sewa', 'Sewa dibayar untuk berapa bulan sekali?'),
    Cause.COMMITMENT: (
        ReasonCode.COMMITMENT_UNKNOWN, 'Masa sewa minimum belum diketahui',
        'Tanyakan masa sewa minimum', 'Berapa bulan masa sewa minimum untuk kamar ini?'),
    Cause.REFUNDABILITY: (
        ReasonCode.REFUNDABILITY_UNKNOWN, 'Belum diketahui apakah deposit dikembalikan',
        'Tanyakan pengembalian deposit', 'Apakah deposit dikembalikan penuh saat keluar, dan apa syaratnya?'),
}


class Finding(NamedTuple):
    reason: Reason
    question: NextQuestion | None = None


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _joined(names: Iterable[str]) -> str:
    *start, last = dict.fromkeys(names)
    return f'{", ".join(start)} dan {last}' if start else last


def _finding(code: ReasonCode, gate: GateName | None, item: str | None, message: str, action: str,
             question: str) -> Finding:
    return Finding(Reason(code=code, message=message, gate=gate, item=item),
                   NextQuestion(item=item or (gate or code).value, action=action, question=question))


def open_line(line: Line, gate: GateName | None = None) -> Finding:
    """Why an amount is unresolved, and what to ask about it."""
    name = _COSTS[line.category][1]
    default = ReasonCode.MOVE_IN_UNKNOWN if gate == GateName.MOVE_IN_CASH else ReasonCode.COST_UNKNOWN
    if line.cause in _CAUSES:
        code, message, action, question = _CAUSES[line.cause]
        if line.cause == Cause.REFUNDABILITY and line.category != 'deposit':
            message = f'Belum diketahui apakah {name} dikembalikan'
            action = f'Tanyakan pengembalian {name}'
            question = f'Apakah {name} dikembalikan saat keluar, dan apa syaratnya?'
    elif line.cause == Cause.DUE_DATE:
        code, message = None, f'Waktu pembayaran {name} belum diketahui'
        action, question = f'Tanyakan waktu pembayaran {name}', f'Apakah {name} harus dibayar saat tanda tangan?'
    else:
        period = '' if line.once else ' bulanan'
        code, message = None, f'{_capital(name)}{period} belum diketahui'
        action = 'Isi biaya perjalanan pulang-pergi' if line.category == TRAVEL else f'Tanyakan {name}{period}'
        question = _AMOUNT_QUESTIONS.get(line.category) or (
            f'Untuk kamar tipe ini, berapa {name}{"" if line.once else " per bulan"}?')
    if line.status == EvidenceStatus.CONFLICTING:
        code, message = ReasonCode.CONFLICTING_EVIDENCE, f'Informasi {name} saling bertentangan'
    return _finding(code or default, gate, line.category, message, action, question)


def open_term(cause: Cause, status: EvidenceStatus) -> Finding:
    """An unresolved minimum commitment or billing interval, for the commitment gate."""
    _, message, action, question = _CAUSES[cause]
    code = ReasonCode.COMMITMENT_UNKNOWN
    if status == EvidenceStatus.CONFLICTING:
        code = ReasonCode.CONFLICTING_EVIDENCE
        name = 'masa sewa minimum' if cause == Cause.COMMITMENT else 'periode pembayaran sewa'
        message = f'Informasi {name} saling bertentangan'
    return _finding(code, GateName.COMMITMENT, None, message, action, question)


def over_limit(gate: GateName, amount: int, limit: int, exact: bool) -> Finding:
    if gate == GateName.RECURRING_BUDGET:
        code, name, bound = ReasonCode.RECURRING_OVER_BUDGET, 'Biaya bulanan', 'anggaran'
    else:
        code, name, bound = ReasonCode.MOVE_IN_OVER_LIMIT, 'Uang awal', 'batas'
    least = '' if exact else 'paling sedikit '
    return Finding(Reason(code=code, gate=gate, amount_idr=amount,
                          message=f'{name} {least}{format_idr(amount)}, {bound} {format_idr(limit)}'))


def commitment_too_long(months: int, limit: int) -> Finding:
    return Finding(Reason(code=ReasonCode.COMMITMENT_TOO_LONG, gate=GateName.COMMITMENT,
                          message=f'Kontrak {months} bulan, batas {limit} bulan'))


def commitment_beyond_stay(months: int, stay: int) -> Finding:
    return _finding(ReasonCode.COMMITMENT_BEYOND_STAY, GateName.COMMITMENT, None,
                    f'Kontrak {months} bulan lebih lama dari rencana tinggal {stay} bulan',
                    'Tentukan batas lama kontrak', f'Apakah Anda bersedia terikat kontrak {months} bulan?')


def facility(item: Facility, present: bool | None, status: EvidenceStatus) -> Finding:
    name = FACILITIES[item]
    if present is False:
        return Finding(Reason(code=ReasonCode.FACILITY_MISSING, gate=GateName.FACILITY, item=item.value,
                              message=f'Tidak ada {name}'))
    conflict = status == EvidenceStatus.CONFLICTING
    return _finding(ReasonCode.CONFLICTING_EVIDENCE if conflict else ReasonCode.FACILITY_UNKNOWN,
                    GateName.FACILITY, item.value,
                    f'Informasi {name} saling bertentangan' if conflict else f'Belum diketahui apakah ada {name}',
                    f'Tanyakan {name}', f'Apakah kamar tipe ini memiliki {name}?')


def freshness(age_days: int | None, limit: int) -> Finding:
    if age_days is not None:
        return Finding(Reason(code=ReasonCode.EVIDENCE_STALE, gate=GateName.FRESHNESS,
                              message=f'Data berumur {age_days} hari, batas {limit} hari'))
    return _finding(ReasonCode.FRESHNESS_UNKNOWN, GateName.FRESHNESS, None,
                    'Tanggal data lebih baru dari tanggal perbandingan', 'Periksa tanggal data',
                    'Kapan informasi kamar ini terakhir diperbarui?')


def commute_too_long(minutes: int, limit: int, exact: bool) -> Finding:
    least = '' if exact else 'paling sedikit '
    return Finding(Reason(code=ReasonCode.COMMUTE_TOO_LONG, gate=GateName.COMMUTE_TIME,
                          message=f'Perjalanan pulang-pergi {least}{minutes} menit, batas {limit} menit'))


def commute_unknown(gate: GateName | None) -> Finding:
    return _finding(ReasonCode.COMMUTE_UNKNOWN, gate, None, 'Waktu perjalanan pulang-pergi belum diketahui',
                    'Isi waktu perjalanan pulang-pergi', 'Berapa menit perjalanan berangkat dan perjalanan pulang?')


def advertised_full() -> Finding:
    return Finding(Reason(code=ReasonCode.ADVERTISED_FULL, gate=GateName.AVAILABILITY,
                          message='Iklan menyebut kamar penuh'))


def availability_unknown(status: EvidenceStatus) -> Finding:
    conflict = status == EvidenceStatus.CONFLICTING
    return _finding(ReasonCode.CONFLICTING_EVIDENCE if conflict else ReasonCode.AVAILABILITY_UNKNOWN,
                    GateName.AVAILABILITY, None,
                    'Informasi ketersediaan saling bertentangan' if conflict
                    else 'Ketersediaan kamar belum diketahui',
                    'Tanyakan ketersediaan kamar', 'Apakah kamar tipe ini masih tersedia?')


def objective_missing() -> Finding:
    return Finding(Reason(code=ReasonCode.OBJECTIVE_MISSING,
                          message='Belum bisa diurutkan karena nilai pembandingnya belum lengkap'))


def promo_applied(first: int, last: int, monthly_idr: int) -> Finding:
    months = f'bulan {first}' if first == last else f'bulan {first} sampai {last}'
    return Finding(Reason(code=ReasonCode.PROMO_APPLIED, item='promo_rent', amount_idr=monthly_idr,
                          message=f'Harga promo {format_idr(monthly_idr)} berlaku pada {months}'))


def upfront_prepayment(months: int, amount: int | None) -> Finding:
    money = '' if amount is None else f' sebesar {format_idr(amount)}'
    return Finding(Reason(code=ReasonCode.UPFRONT_PREPAYMENT, item='rent', amount_idr=amount,
                          message=f'Sewa dibayar {months} bulan sekaligus{money}'))


def rent_after_stay(amount: int, exact: bool) -> Finding:
    least = '' if exact else 'paling sedikit '
    return Finding(Reason(code=ReasonCode.COMMITMENT_BEYOND_STAY, item='rent', amount_idr=amount,
                          message=f'Sewa setelah masa tinggal tetap harus dibayar, {least}{format_idr(amount)}'))


def assumption_applied(assumption: Assumption, item: str | None) -> Finding:
    field, value = assumption.field, assumption.value
    amount = value if field.endswith('_idr') else None
    if field == AssumptionField.CHARGE_AMOUNT:
        what = f'{_COSTS[item or ""][1]} {format_idr(value)}'  # type: ignore[arg-type]
    elif field == AssumptionField.CHARGE_REFUNDABLE:
        what = 'deposit dikembalikan' if value == 'refundable' else 'deposit tidak dikembalikan'
        if item != 'deposit':
            what = what.replace('deposit', _COSTS[item or ''][1])
    elif field == AssumptionField.PROMO_ELIGIBILITY:
        what = 'harga promo berlaku' if value == 'confirmed' else 'harga promo tidak berlaku'
    elif field == AssumptionField.FACILITY_PRESENT:
        what = f'{"ada" if value else "tidak ada"} {FACILITIES[Facility(item)]}'
    elif field == AssumptionField.BILLING_INTERVAL:
        what = f'sewa dibayar tiap {value} bulan'
    elif field == AssumptionField.MINIMUM_COMMITMENT:
        what = f'masa sewa minimum {value} bulan'
    elif field == AssumptionField.AVAILABILITY:
        what = 'kamar tersedia' if value == 'available' else 'kamar penuh'
    else:
        leg = 'berangkat' if 'outbound' in field else 'pulang'
        what = f'ongkos {leg} {format_idr(value)}' if amount is not None else f'waktu {leg} {value} menit'  # type: ignore[arg-type]
    return Finding(Reason(code=ReasonCode.ASSUMPTION_APPLIED, item=item, amount_idr=amount,  # type: ignore[arg-type]
                          message=f'Memakai perkiraan Anda: {what}'))


def budget_threshold(categories: Iterable[str], amount: int, combined: bool) -> str:
    names = _joined(_COSTS[c][0] for c in categories)
    return f'Batas {"gabungan " if combined else ""}{names} agar sesuai anggaran {format_idr(amount)}/bulan'


def rival_threshold(categories: Iterable[str], amount: int, combined: bool, offer_id: str, against_id: str) -> str:
    names = _joined(_COSTS[c][0] for c in categories)
    return (f'Jika {"total " if combined else ""}{names} di bawah {format_idr(amount)} per bulan, '
            f'{offer_id} lebih murah dari {against_id}.')
