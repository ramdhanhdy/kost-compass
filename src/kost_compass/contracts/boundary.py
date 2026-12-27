"""JSON and JSONL file boundaries for offers and scenarios."""

from __future__ import annotations

from pathlib import Path

from .base import ContractError, FieldError
from .offers import OfferBundle
from .scenarios import Scenario

__all__ = ['parse_offers', 'read_offers', 'read_scenario']


def parse_offers(text: str) -> tuple[OfferBundle, ...]:
    """Read JSONL. Errors from every line are reported with paths such as ``line[2].offer.version``."""
    offers: list[OfferBundle] = []
    errors: list[FieldError] = []
    seen: dict[str, int] = {}
    # Not splitlines(): U+2028 and similar are legal inside JSON strings.
    for number, line in enumerate(text.split('\n'), 1):
        if not line.strip():
            continue
        path = f'line[{number}]'
        try:
            bundle = OfferBundle.from_json(line)
        except ContractError as error:
            errors.extend(error.under(path))
            continue
        if bundle.offer_id in seen:
            errors.append(FieldError(f'{path}.offer.offer_id', 'duplicate_id',
                                     f'already used on line {seen[bundle.offer_id]}'))
        seen.setdefault(bundle.offer_id, number)
        offers.append(bundle)
    if errors:
        raise ContractError(errors)
    return tuple(offers)


def read_offers(path: Path) -> tuple[OfferBundle, ...]:
    return parse_offers(path.read_text(encoding='utf-8-sig'))


def read_scenario(path: Path) -> Scenario:
    return Scenario.from_json(path.read_text(encoding='utf-8-sig'))
