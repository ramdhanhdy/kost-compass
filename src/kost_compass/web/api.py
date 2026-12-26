"""The local HTTP boundary of handoff section 10. No route fetches a URL or calls a provider."""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request

from ..contracts import FieldError, OfferBundle, ReviewDecision, Scenario, StaleVersionError, parse_json
from ..decision import compare_offers
from ..ingest import importer
from .errors import ApiError, field_views
from .present import assessments
from .state import AppState, with_assumptions

MAX_JSON_BYTES = 200_000
_CHANGES = ('office_days_per_month', 'stay_months', 'recurring_budget_idr', 'move_in_limit_idr',
            'max_roundtrip_minutes', 'mode', 'objective', 'max_commitment_months', 'max_evidence_age_days',
            'require_advertised_available', 'must_have')

router = APIRouter(prefix='/api')


def _state(request: Request) -> AppState:
    return request.app.state.kost


async def _bytes(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise ApiError(413, 'too_large')
    return bytes(data)


def _invalid(path: str, code: str) -> ApiError:
    return ApiError(422, 'invalid_request', [FieldError(path, code, code)])


async def _object(request: Request, allowed: Sequence[str]) -> dict[str, Any]:
    try:
        data = parse_json((await _bytes(request, MAX_JSON_BYTES)).decode('utf-8') or '{}')
    except UnicodeDecodeError:
        raise _invalid('body', 'invalid_encoding') from None
    if not isinstance(data, dict):
        raise _invalid('body', 'invalid_type')
    unknown = [FieldError(key, 'unknown_field', 'is not accepted') for key in data if key not in allowed]
    if unknown:
        raise ApiError(422, 'invalid_request', unknown)
    return data


def _selected(state: AppState, offer_ids: Any) -> tuple[OfferBundle, ...]:
    offers = state.offers
    if offer_ids is None:
        return offers
    if not isinstance(offer_ids, list) or not all(isinstance(i, str) for i in offer_ids):
        raise _invalid('offer_ids', 'invalid_type')
    by_id = {o.offer_id: o for o in offers}
    if any(i not in by_id for i in offer_ids):
        raise ApiError(404, 'not_found', [FieldError('offer_ids', 'unknown_value', 'unknown offer')])
    return tuple(by_id[i] for i in dict.fromkeys(offer_ids))


def _scenario(state: AppState, offers: Sequence[OfferBundle], data: Any) -> Scenario:
    if data is None:
        return state.base_scenario(offers)
    if not isinstance(data, dict):
        raise _invalid('scenario', 'invalid_type')
    return Scenario.from_dict(data)


@router.post('/compare')
async def compare(request: Request) -> dict:
    state = _state(request)
    data = await _object(request, ('scenario', 'offer_ids'))
    offers = _selected(state, data.get('offer_ids'))
    result = compare_offers(offers, _scenario(state, offers, data.get('scenario')))
    links = {a.offer_id: {'offer': f'/api/offers/{a.offer_id}', 'claim_ids': list(a.claim_ids)}
             for a in assessments(result)}
    return {**result.to_dict(), 'evidence_links': links}


@router.post('/scenarios/preview')
async def preview(request: Request) -> dict:
    """What a temporary change would do. Nothing is stored."""
    state = _state(request)
    data = await _object(request, ('scenario', 'offer_ids', 'changes', 'assumptions'))
    offers = _selected(state, data.get('offer_ids'))
    scenario = _scenario(state, offers, data.get('scenario'))

    changed = scenario.to_dict()
    changes, extra = data.get('changes') or {}, data.get('assumptions') or []
    if not isinstance(changes, dict) or not isinstance(extra, list):
        raise _invalid('changes', 'invalid_type')
    for key, value in changes.items():
        if key not in _CHANGES:
            raise _invalid(f'changes.{key}', 'unknown_field')
        changed[key] = value
    added = []
    for i, item in enumerate(extra):
        if not isinstance(item, dict) or not {'offer_id', 'field', 'value'} <= item.keys():
            raise _invalid(f'assumptions[{i}]', 'required')
        added.append({'assumption_id': f'preview-{i}', 'key': None, 'created_at': changed['as_of'], **item})
    with_assumptions(changed, added)

    before = compare_offers(offers, scenario)
    after = compare_offers(offers, Scenario.from_dict(changed))
    old = {a.offer_id: a for a in assessments(before)}
    delta, constraints, thresholds = {}, [], {}
    for item in assessments(after):
        was = old[item.offer_id]
        first, second = was.recurring_idr, item.recurring_idr
        delta[item.offer_id] = {
            'status_before': was.status, 'status_after': item.status,
            'recurring_before_idr': first, 'recurring_after_idr': second,
            'recurring_change_idr': None if first is None or second is None else second - first,
        }
        earlier = {(g.gate, g.item, g.outcome) for g in was.gates}
        for gate in item.gates:
            if gate.outcome in ('fail', 'unknown', 'conflict') and (gate.gate, gate.item, gate.outcome) not in earlier:
                constraints.append({'offer_id': item.offer_id, 'gate': gate.gate, 'item': gate.item,
                                    'outcome': gate.outcome})
        if item.budget_threshold_text:
            thresholds[item.offer_id] = {'amount_idr': item.budget_threshold_idr, 'text': item.budget_threshold_text}

    def summary(result) -> dict:
        return {'scenario_hash': result.scenario_hash,
                **{group: [a.offer_id for a in getattr(result, group)]
                   for group in ('eligible', 'unranked', 'review', 'excluded')}}

    return {'before': summary(before), 'after': summary(after), 'delta': delta, 'thresholds': thresholds,
            'newly_active_constraints': constraints}


def _offer(state: AppState, offer_id: str) -> OfferBundle:
    bundle = state.store.get_offer(offer_id)
    if bundle is None:
        raise ApiError(404, 'not_found')
    return bundle


@router.get('/offers/{offer_id:path}')
def offer_detail(offer_id: str, request: Request) -> dict:
    state = _state(request)
    bundle = _offer(state, offer_id)
    data = bundle.to_dict()
    for observation in data['observations']:
        del observation['private_artifact_ref']
    for route in data['routes']:
        del route['origin_ref']  # may identify the renter's own places
    store = state.store
    property_id = bundle.property.property_id if bundle.property else None
    data['offer_id'] = offer_id
    data['alternatives'] = [o.offer_id for o in state.offers
                            if property_id and o.offer_id != offer_id and o.property
                            and o.property.property_id == property_id]
    data['history'] = [{'version': o.offer.version, 'observation_id': o.offer.observation_id}
                       for o in store.offer_history(offer_id)]
    data['claim_versions'] = {c.claim_id: store.claim_version(c.claim_id) for c in bundle.claims}
    data['reviews'] = [r.to_dict() for c in bundle.claims for r in store.list_reviews(c.claim_id)]
    data['conflicts'] = [c.claim_id for c in bundle.claims if c.status == 'conflicting']
    return data


def _local(request: Request) -> None:
    """Mutations are off unless the app was given a token. A custom header also blocks cross-site forms."""
    token = request.app.state.token
    if token is None:
        raise ApiError(403, 'local_only')
    if not hmac.compare_digest(request.headers.get('x-kost-token', '').encode(), token.encode()):
        raise ApiError(401, 'unauthorized')


@router.post('/import')
async def import_offers(request: Request, format: str = 'jsonl', commit: bool = False,
                        name: str = 'unggahan') -> dict:
    """The raw request body is the file. Without ``commit=true`` this only reports."""
    _local(request)
    state = _state(request)
    if format not in ('jsonl', 'csv'):
        raise _invalid('format', 'unknown_value')
    data = await _bytes(request, importer.MAX_BYTES)
    plan = importer.plan_import(data, format, document=name, now=datetime.now(timezone.utc), store=state.store)
    errors = list(plan.errors)
    if state.offers and any(b.data_kind != state.data_kind for b in plan.bundles):
        errors.append(FieldError('file', 'mixed_data_kinds', 'differs from the stored data'))
    if commit and errors:
        raise ApiError(422, 'invalid_request', errors)
    sightings = importer.commit_import(plan, state.store) if commit else ()
    return {
        'ok': not errors, 'committed': commit, 'rows': plan.rows,
        'offer_ids': [b.offer_id for b in plan.bundles], 'errors': field_views(errors),
        'duplicates': [{'row': d.row, 'kind': d.kind, 'offer_id': d.offer_id, 'other_row': d.other_row}
                       for d in plan.duplicates],
        'redactions': plan.redactions, 'sightings': [s.to_dict() for s in sightings],
    }


@router.post('/reviews')
async def add_review(request: Request) -> dict:
    _local(request)
    state = _state(request)
    data = await _object(request, ('claim_id', 'claim_version', 'action', 'after_value', 'reason', 'reviewer'))
    claim = next((c for o in state.offers for c in o.claims if c.claim_id == data.get('claim_id')), None)
    if claim is None:
        raise ApiError(404, 'not_found')
    before = claim.normalized_value
    for earlier in state.store.list_reviews(claim.claim_id):
        if earlier.action == 'correct':
            before = earlier.after_value
    decision = ReviewDecision.from_dict({
        'reviewer': 'peninjau-lokal', **data,
        'decision_id': f'rev-{uuid.uuid4().hex}', 'before_value': before,
        'after_value': data.get('after_value') if data.get('action') == 'correct' else before,
        'decided_at': datetime.now(timezone.utc).isoformat(),
    })
    try:
        version = state.store.add_review(decision)
    except StaleVersionError:
        raise ApiError(409, 'stale_version') from None
    return {'decision_id': decision.decision_id, 'claim_id': claim.claim_id, 'claim_version': version}


@router.get('/runs/{run_id}')
def run_detail(run_id: str, request: Request) -> dict:
    run = _state(request).store.get_run(run_id)
    if run is None:
        raise ApiError(404, 'not_found')
    data = run.to_dict()
    keep = ('run_id', 'code_sha', 'input_manifest_digest', 'data_kind', 'task', 'started_at', 'attempts',
            'elapsed_ms', 'usage', 'counts', 'status', 'error_category')
    return {key: data[key] for key in keep}
