"""Nilai kost: one value out of 100 for a room, with the parts it is made of.

Weights and rules were approved on 27 December 2026; see docs/design/05-user-stories.md.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import asin, cos, radians, sin, sqrt
from statistics import median
from typing import Any

ELECTRICITY_IDR = 250_000  # never shown: it only makes rents with and without electricity comparable
WEIGHTS = {'price': 40, 'room': 20, 'shared': 20, 'rating': 20}
ROOM_BASICS = ('ac', 'bath', 'hot', 'bed', 'wardrobe', 'desk')
SHARED_BASICS = ('wifi', 'kitchen', 'laundry', 'cleaning', 'moto', 'cctv')
FEWEST_FACTS = 4  # of the twelve above. A shorter ad says too little: a low value would judge the ad, not the kost
NEARBY_KM, WIDER_KM, FEWEST_PEERS = 2.5, 5, 5
FAIR = 60  # the score of a price equal to the median
USUAL_RATING, LEAN = 4.5, 5  # a rating counts as if five more people had given the usual one, so few reviews move it little
LOW_RATING, LOW_RATING_CAP, LOW_RATING_REVIEWS = 3.0, 50, 3


def distance_km(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    half = sin(radians(b['lat'] - a['lat']) / 2) ** 2 + cos(radians(a['lat'])) * cos(radians(b['lat'])) * sin(radians(b['lon'] - a['lon']) / 2) ** 2
    return 12_742 * asin(sqrt(half))


def monthly_cost(room: Mapping[str, Any]) -> int:
    return room['rent'] + (0 if room.get('electricity') is True else ELECTRICITY_IDR)


def peer_costs(home: Mapping[str, Any], room: Mapping[str, Any], homes: Sequence[Mapping[str, Any]]) -> list[int]:
    """The cheapest comparable room of every kost nearby, looking further when too few are close.

    Comparable: the same private bathroom and AC.
    """
    def kind(r: Mapping[str, Any]) -> tuple[bool, bool]:
        return 'bath' in r['has'], 'ac' in r['has']

    found = []
    for other in homes:
        if other is not home and (away := distance_km(home, other)) <= WIDER_KM:
            costs = [monthly_cost(r) for r in other['rooms'] if kind(r) == kind(room)]
            if costs:
                found.append((away, min(costs)))
    near = [cost for away, cost in found if away <= NEARBY_KM]
    return near if len(near) >= FEWEST_PEERS else [cost for _, cost in found]


def price_score(gap: float) -> float:
    """``gap`` is the share above (+) or below (-) the median. Best at a quarter below; much further is a question, not a plus."""
    if gap > 0:
        return max(0, FAIR - 120 * gap)
    return FAIR - 160 * gap if gap >= -0.25 else max(FAIR, 100 + (gap + 0.25) * 40 / 0.15)


def leaning_rating(rating: float, reviews: int | None) -> float:
    """An unknown number of reviews is read as one: Google Maps places without a count are small."""
    count = reviews or 1
    return (count * rating + LEAN * USUAL_RATING) / (count + LEAN)


def room_value(home: Mapping[str, Any], room: Mapping[str, Any], homes: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """``home`` needs lat, lon, shared, rating, reviews and rooms; a room needs rent, electricity and has.

    None when the ad names too few facilities to judge the room, or to know which rooms its price compares with.
    """
    if sum(key in room['has'] for key in ROOM_BASICS) + sum(key in home['shared'] for key in SHARED_BASICS) < FEWEST_FACTS:
        return None
    parts: dict[str, dict[str, Any]] = {}
    if room['has']:
        have = sum(key in room['has'] for key in ROOM_BASICS)
        parts['room'] = {'score': 100 * have / len(ROOM_BASICS), 'have': have, 'of': len(ROOM_BASICS)}
    if home['shared']:
        have = sum(key in home['shared'] for key in SHARED_BASICS)
        parts['shared'] = {'score': 100 * have / len(SHARED_BASICS), 'have': have, 'of': len(SHARED_BASICS)}
    rating = home.get('rating')
    if rating is not None:
        parts['rating'] = {'score': max(0, min(100, (leaning_rating(rating, home.get('reviews')) - 3) * 50))}
    peers = peer_costs(home, room, homes)
    if len(peers) >= FEWEST_PEERS:
        gap = monthly_cost(room) / median(peers) - 1
        parts['price'] = {'score': price_score(gap), 'gap': round(gap * 100), 'peers': len(peers)}
    # Without comparable prices the price is neutral, so facilities alone cannot reach 100. It is not shown.
    scores = {'price': FAIR} | {key: part['score'] for key, part in parts.items()}
    total = sum(WEIGHTS[key] * score for key, score in scores.items()) / sum(WEIGHTS[key] for key in scores)
    if rating is not None and rating < LOW_RATING and (home.get('reviews') or 0) >= LOW_RATING_REVIEWS:
        total = min(total, LOW_RATING_CAP)
    return {'total': round(total)} | {key: part | {'score': round(part['score'])} for key, part in parts.items()}
