"""Builders for the decision tests. Every offer and amount is invented (simulasi)."""

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from kost_compass.contracts import (
    Assumption, Availability, Charge, FacilityFact, MonthsFact, read_offers, read_scenario,
)

DEMO = Path(__file__).resolve().parents[2] / 'examples' / 'demo'
OFFERS = {offer.offer_id: offer for offer in read_offers(DEMO / 'offers.jsonl')}
OFFICE20 = read_scenario(DEMO / 'office20.json')
# No gates and no assumptions: tests switch on what they need.
OPEN = replace(OFFICE20, recurring_budget_idr=None, move_in_limit_idr=None, max_roundtrip_minutes=None,
               must_have=(), assumptions=(), required_charges=('rent',))
AT = datetime(2026, 12, 26, 5, tzinfo=timezone.utc)
CLAIM = ('clm-A-rent',)  # any claim of the template offer; these tests do not read it


def charge(category, amount=None, **changes):
    """Observed when the amount is given, otherwise unknown."""
    bounded = 'amount_min_idr' in changes or 'amount_max_idr' in changes
    fields = dict(
        charge_id=f'chg-{category}', offer_version=1, category=category, treatment='payable', amount_idr=amount,
        cadence='one_time' if category in ('deposit', 'setup_fee') else 'monthly',
        due_at='signing' if category in ('rent', 'promo_rent', 'deposit', 'setup_fee') else 'during_month',
        status='unknown' if amount is None and not bounded else 'observed', claim_ids=CLAIM)
    if category == 'deposit':
        fields['refundable'] = 'refundable'
    if category == 'promo_rent':
        fields['promo_eligibility'] = 'confirmed'
    if changes.get('treatment') == 'included':
        fields.update(status='observed', included_in='chg-rent')
    return Charge(**(fields | changes))


def months(value, status=None):
    return MonthsFact(months=value, status=status or ('unknown' if value is None else 'observed'),
                      claim_ids=CLAIM if value is not None else ())


def make_offer(*charges, offer_id='X', interval=1, commitment=1, availability='available', trip=(0, 0),
               minutes=(20, 20), bathroom=True, **route):
    """One offer with the given charges and one route. ``trip`` is cost per leg."""
    base = OFFERS['A']
    fact = FacilityFact(facility='private_bathroom', present=bathroom,
                        status='unknown' if bathroom is None else 'observed', claim_ids=CLAIM)
    return replace(
        base,
        offer=replace(
            base.offer, offer_id=offer_id, charges=charges,
            billing_interval=interval if isinstance(interval, MonthsFact) else months(interval),
            minimum_commitment=commitment if isinstance(commitment, MonthsFact) else months(commitment),
            availability=Availability(state=availability,
                                      status='unknown' if availability == 'unknown' else 'observed',
                                      claim_ids=CLAIM)),
        room_type=replace(base.room_type, facilities=(fact,)),
        routes=(replace(base.routes[0], outbound_minutes=minutes[0], return_minutes=minutes[1],
                        outbound_cost_idr=trip[0], return_cost_idr=trip[1], **route),))


def assume(field, value, key=None, offer_id='X', assumption_id=None):
    return Assumption(assumption_id=assumption_id or f'asm-{offer_id}-{field}-{key}', offer_id=offer_id, field=field,
                      key=key, value=value, created_at=AT)


def everyone(result):
    return result.eligible + result.unranked + result.review + result.excluded


def codes(reasons):
    return [str(reason.code) for reason in reasons]
