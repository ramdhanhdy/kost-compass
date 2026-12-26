"""Tables are the only source of the charts, and their files are byte-stable."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
import io

from .metrics import decimal

UNAVAILABLE = 'unavailable'


@dataclass(slots=True)
class Table:
    name: str
    columns: tuple[str, ...]
    rows: list[tuple] = field(default_factory=list)

    def add(self, *row: object) -> None:
        if len(row) != len(self.columns):
            raise ValueError(f'{self.name}: {len(row)} values for {len(self.columns)} columns')
        self.rows.append(row)

    def records(self) -> list[dict[str, object]]:
        return [dict(zip(self.columns, row)) for row in self.rows]

    def to_csv(self, data_kind: str) -> str:
        """The first column repeats the data kind, so a copied row keeps its label."""
        out = io.StringIO()
        writer = csv.writer(out, lineterminator='\n')
        writer.writerow(('data_kind', *self.columns))
        writer.writerows((data_kind, *map(_cell, row)) for row in self.rows)
        return out.getvalue()


def _cell(value: object) -> str:
    if value is None:
        return UNAVAILABLE
    if isinstance(value, Fraction):
        return str(decimal(value))
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, (tuple, list)):
        return ' '.join(value)
    if isinstance(value, Decimal):
        return format(value, 'f')
    return str(value)
