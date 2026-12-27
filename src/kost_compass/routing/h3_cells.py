"""H3 resolution 9 cells (about 175 m across an edge): nearby rooms share one cached route."""

from __future__ import annotations

import h3

RESOLUTION = 9


def latlng_to_res9_cell(lat: float, lon: float) -> str:
    return h3.latlng_to_cell(lat, lon, RESOLUTION)


def cell_to_latlng(cell: str) -> tuple[float, float]:
    return h3.cell_to_latlng(cell)
