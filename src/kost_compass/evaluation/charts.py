"""Small SVG charts drawn from tables. Each carries the data label and names its table."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from html import escape

from .tables import Table

WIDTH, HEIGHT = 760, 440
LEFT, RIGHT, TOP, BOTTOM = 84, 110, 84, 92
# Dark enough on white; each series also has its own dash and a text label.
COLORS = ('#1b5e9b', '#a8480b', '#2b6e3f', '#7a3b8f', '#8a1c3c', '#4a4a4a')
DASHES = ('', '8 4', '2 4', '10 3 2 3', '5 5', '1 3')


def _x(share: float) -> float:
    return round(LEFT + share * (WIDTH - LEFT - RIGHT), 1)


def _y(share: float) -> float:
    return round(HEIGHT - BOTTOM - share * (HEIGHT - TOP - BOTTOM), 1)


def _text(x: float, y: float, words: str, *, size: int = 13, anchor: str = 'start', extra: str = '') -> str:
    return f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}"{extra}>{escape(words)}</text>'


def _frame(title: str, label: str, source: str, x_title: str, y_title: str,
           y_ticks: Sequence[tuple[float, str]], body: Sequence[str]) -> str:
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
             f'aria-label="{escape(f"{title}. {label}", quote=True)}" font-family="sans-serif" fill="#1a1a1a">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
             _text(16, 28, title, size=17, extra=' font-weight="bold"'),
             _text(16, 50, label, extra=' fill="#8a1c3c" font-weight="bold"')]
    for share, words in y_ticks:
        parts.append(f'<line x1="{LEFT}" y1="{_y(share)}" x2="{WIDTH - RIGHT}" y2="{_y(share)}" stroke="#d5d5d5"/>')
        parts.append(_text(LEFT - 8, _y(share) + 4, words, size=12, anchor='end'))
    parts += body
    parts += [_text(LEFT, TOP - 12, y_title, size=12), _text(_x(0.5), HEIGHT - 34, x_title, anchor='middle'),
              _text(16, HEIGHT - 10, f'Source table: {source}', size=11), '</svg>', '']
    return '\n'.join(parts)


SHARE_TICKS = [(i / 4, f'{25 * i}%') for i in range(5)]


def interval_chart(table: Table, prefix: str, title: str, y_title: str, label: str) -> str | None:
    """One point per metric with its 95% interval and sample size."""
    rows = [row for row in table.records() if str(row['metric']).startswith(prefix) and row['value'] is not None]
    if not rows:
        return None
    body = []
    for i, row in enumerate(rows):
        x, color = _x((i + 0.5) / len(rows)), COLORS[i % len(COLORS)]
        value, low, high = row['value'], row['ci_low'], row['ci_high']
        if low is not None:
            body.append(f'<path d="M{x} {_y(float(low))}V{_y(float(high))}M{x - 8} {_y(float(low))}h16'
                        f'M{x - 8} {_y(float(high))}h16" stroke="{color}" stroke-width="2" fill="none"/>')
        body.append(f'<circle cx="{x}" cy="{_y(float(value))}" r="6" fill="{color}"/>')
        body.append(_text(x + 12, _y(float(value)) + 4, f'{float(value) * 100:.0f}%'))
        body.append(_text(x, _y(0) + 18, str(row['metric']).removeprefix(prefix), anchor='middle'))
        groups = '' if row['groups'] is None else f', {row["groups"]} properties'
        body.append(_text(x, _y(0) + 33, f'n = {row["denominator"]}{groups}', size=11, anchor='middle'))
    return _frame(title, label, f'{table.name}.csv', 'Bars are 95% intervals from resampling whole properties'
                  if any(row['ci_low'] is not None for row in rows) else 'Too few properties for an interval',
                  y_title, SHARE_TICKS, body)


def coverage_chart(table: Table, label: str) -> str | None:
    """Error share against coverage for each system on development data."""
    series: dict[str, list[tuple[float, float]]] = {}
    for row in table.records():
        if row['error_share'] is not None:
            series.setdefault(str(row['system']), []).append((float(row['coverage']), float(row['error_share'])))
    if not series:
        return None
    body = [_text(_x(i / 4), _y(0) + 18, f'{25 * i}%', size=12, anchor='middle') for i in range(5)]
    for i, (name, points) in enumerate(series.items()):
        color = COLORS[i % len(COLORS)]
        points = sorted(set(points))
        body.append(_line([(_x(x), _y(y)) for x, y in points], i))
        body += [f'<circle cx="{_x(x)}" cy="{_y(y)}" r="4" fill="{color}"/>' for x, y in points]
        # A legend row per system: the end points of two curves can coincide.
        body.append(_line([(LEFT + 12, TOP + 12 + 18 * i), (LEFT + 44, TOP + 12 + 18 * i)], i))
        body.append(_text(LEFT + 52, TOP + 16 + 18 * i, name, size=12))
    return _frame('Errors among answered questions as coverage grows', label, f'{table.name}.csv',
                  'Share of questions answered (development split)', 'Errors among answered', SHARE_TICKS, body)


def _line(points: Sequence[tuple[float, float]], series: int) -> str:
    path = ' '.join(f'{x},{y}' for x, y in points)
    dash = DASHES[series % len(DASHES)]
    return (f'<polyline points="{path}" fill="none" stroke="{COLORS[series % len(COLORS)]}" stroke-width="2"'
            + (f' stroke-dasharray="{dash}"' if dash else '') + '/>')


def attendance_chart(costs: Table, label: str) -> str | None:
    """Ordinary monthly cost against office days for the offers that rank first or second."""
    rows = costs.records()
    if not rows:
        return None
    scenario = rows[0]['scenario']
    rows = [row for row in rows if row['scenario'] == scenario and row['recurring_idr'] is not None]
    leading = sorted({str(row['offer']) for row in rows if row['place'] is not None and row['place'] <= 2})
    shown = 'Offers that rank first or second at some attendance'
    if len(leading) > len(COLORS):
        shown = f'{len(COLORS)} of the {len(leading)} offers that rank first or second at some attendance'
        leading = leading[:len(COLORS)]
    rows = [row for row in rows if row['offer'] in leading]
    days = sorted({row['office_days'] for row in rows})
    if len(days) < 2:
        return None
    amounts = [row['recurring_idr'] for row in rows]
    step = 200_000
    low, high = min(amounts) // step * step, (max(amounts) // step + 1) * step
    while (high - low) // step > 7:
        step *= 2
        low, high = low // step * step, (high + step - 1) // step * step
    ticks = [((amount - low) / (high - low), f'Rp{Decimal(amount) / 1_000_000:.1f} jt')
             for amount in range(low, high + 1, step)]
    span = days[-1] - days[0]
    body = [_text(_x((day - days[0]) / span), _y(0) + 18, str(day), size=12, anchor='middle') for day in days]
    ends = []
    for i, offer in enumerate(leading):
        points = [(_x((row['office_days'] - days[0]) / span), _y((row['recurring_idr'] - low) / (high - low)))
                  for row in rows if row['offer'] == offer]
        body.append(_line(points, i))
        ends.append((points[-1][1], points[-1][0], offer))
    placed = float('-inf')
    for y, x, offer in sorted(ends):
        placed = max(y, placed + 15)  # keep end labels apart
        body.append(_text(x + 8, placed + 4, f'Offer {offer}', size=12))
    return _frame(f'Ordinary monthly cost by office days ({scenario})', label, f'{costs.name}.csv',
                  'Office days per month', f'{shown}. A line does not mean that every limit is met.', ticks, body)
