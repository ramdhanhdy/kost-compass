"""The FastAPI application: five server-rendered screens over one scenario held in the URL."""

from __future__ import annotations

import mimetypes
from collections.abc import Sequence
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..contracts import ContractError, DestinationPin, SpatialFilters, Store, TravelMode
from ..decision import compare_offers
from ..geo import haversine_km
from ..ingest.listings import DESTINATIONS
from ..routing.h3_cells import latlng_to_res9_cell
from ..routing.service import attach_office_routes
from . import present
from .api import router
from .errors import ApiError, body, field_views
from .spatial import (
    InMemorySpatialCatalog,
    SpatialCandidate,
    SpatialCatalog,
    SpatialSearchService,
    create_spatial_router,
)
from .state import (
    FILTERS,
    OFFICE_PIN_KEYS,
    OVERRIDE,
    AppState,
    filter_choices,
    filtered,
    is_state_key,
    load_state,
    parse_office_pin_params,
    scenario_from_params,
)

LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')
_HERE = Path(__file__).parent
_SHOWN = 20  # rooms on the first page of a long list
# Path, name and the short name for a phone.
_PAGES = {
    'bandingkan': ('/', 'Bandingkan', 'Bandingkan'),
    'biaya': ('/biaya', 'Rincian biaya', 'Biaya'),
    'perubahan': ('/perubahan', 'Perjalanan', 'Perjalanan'),
    'bukti': ('/bukti', 'Detail iklan', 'Detail'),
}
mimetypes.add_type('font/woff2', '.woff2')  # not in every system's table
_HEADERS = {
    'Content-Security-Policy': "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
}

templates = Jinja2Templates(directory=_HERE / 'templates')
templates.env.filters.update(
    rupiah=lambda amount: present.figures(present.rupiah(amount)), figures=present.figures,
    grouped=present.grouped, input_label=present.input_label)
for _name in ('STATUS', 'ORIGINS', 'CATEGORIES', 'FACILITIES', 'MODES', 'OBJECTIVES'):
    templates.env.globals[_name] = getattr(present, _name)


def _version() -> str:
    try:
        return version('kost-compass')
    except PackageNotFoundError:
        return '0.1.0'


class _Page:
    """The offers, the scenario the URL describes and its comparison."""

    def __init__(self, request: Request, name: str):
        self.request, self.name = request, name
        self.state: AppState = request.app.state.kost
        self.pairs = request.query_params.multi_items()
        self.kept = [(k, v) for k, v in self.pairs if is_state_key(k)]
        everything = self.state.offers
        self.real = self.state.listings is not None
        self.choices = filter_choices(everything) if self.real else None
        params = dict(self.kept)
        self.errors: list[dict] = []
        office_pin: tuple[str, float, float] | None = None
        radius_m = 10_000
        if self.real:
            try:
                office_pin, radius_m = parse_office_pin_params(params)
            except ContractError as error:
                self.errors = field_views(error.errors)
        self.travels = not self.real or office_pin is not None or params.get('tempat', '') in DESTINATIONS
        if not self.travels:
            self.kept = [(k, v) for k, v in self.kept if k not in ('hari', 'menit', 'moda', 'tempat', *OFFICE_PIN_KEYS)
                         and (k, v) != ('tujuan', 'fastest_commute')]
        offers = filtered(everything, params) if self.real else everything
        if self.real and office_pin is not None:
            offers = _attach_custom_pin_routes(request.app.state.spatial_service, offers, office_pin, radius_m)
        self.total, self.filtering = len(everything), any(params.get(k) for k in FILTERS)
        self.offers = {o.offer_id: o for o in offers}
        base = self.state.base_scenario(offers, params)
        try:
            self.scenario = scenario_from_params(base, self.kept)
            self.result = compare_offers(offers, self.scenario)
        except ContractError as error:
            # Show what is wrong and fall back to the unchanged scenario.
            self.errors.extend(field_views(error.errors))
            self.scenario, self.result = base, compare_offers(offers, base)

    def url(self, page: str, drop: Sequence[str] = (), **changes: object) -> str:
        """Another page with the same scenario, some parameters changed or dropped."""
        pairs = [(k, v) for k, v in self.kept if k not in drop and k not in changes]
        pairs += [(k, str(v)) for k, v in changes.items()]
        return _PAGES[page][0] + (f'?{urlencode(pairs)}' if pairs else '')

    def hidden(self, *drop: str) -> list[tuple[str, str]]:
        """State a form must carry along because it has no control for it."""
        return [(k, v) for k, v in self.kept if k not in drop]

    def last(self, key: str, default: str = '') -> str:
        return dict(self.pairs).get(key, default)

    def shortlist(self) -> tuple:
        offers = tuple(self.offers.values())
        if len(offers) <= present.FEW:
            return offers
        key = (replace(self.scenario, office_days_per_month=0).scenario_hash, tuple(self.offers))
        cache = self.state.leaders
        if key not in cache:
            if len(cache) > 50:
                cache.clear()
            cache[key] = present.leaders(offers, self.scenario)
        return present.shortlist(offers, self.result, cache[key])

    def chosen(self) -> str | None:
        """The offer named by ``kamar``, or the first in comparison order."""
        wanted = self.last('kamar')
        if wanted:
            if wanted not in self.offers:
                raise HTTPException(404)
            return wanted
        return next((a.offer_id for a in present.assessments(self.result)), None)

    def render(self, template: str, **context: object) -> Response:
        overrides = [(k, v) for k, v in self.kept if k.startswith(OVERRIDE) and v.strip()]
        return templates.TemplateResponse(self.request, template, {
            'page': self, 'pages': {k: v for k, v in _PAGES.items() if self.travels or k != 'perubahan'},
            'travels': self.travels, 'scenario': self.scenario, 'result': self.result,
            'synthetic': self.result.data_kind == 'synthetic', 'errors': self.errors, 'real': self.real,
            'names': {i: present.offer_name(o) for i, o in self.offers.items()},
            'modes': {k: v for k, v in present.MODES.items() if not self.real or k in ('ride_hailing', 'motorcycle')},
            'override_keys': [k for k, _ in overrides], **context,
        }, status_code=422 if self.errors else 200)


def _rows(page: _Page) -> list[dict]:
    return present.rows(page.result, page.offers, page.scenario)


def _row(page: _Page, offer_id: str) -> dict:
    only = [a for a in present.assessments(page.result) if a.offer_id == offer_id]
    return present.rows(page.result, page.offers, page.scenario, only)[0]


class _LiveStateSpatialCatalog:
    """Adapts ``AppState.offers`` dynamically into a ``SpatialCatalog`` for ``POST /api/search``."""

    def __init__(self, state: AppState):
        self._state = state

    def query_candidates(
        self,
        destination: DestinationPin | None,
        filters: SpatialFilters,
        *,
        dest_h3: str | None = None,
        primary_mode: TravelMode | None = None,
        limit: int = 250,
    ) -> tuple[SpatialCandidate, ...]:
        inner = InMemorySpatialCatalog.from_bundles(self._state.offers)
        return inner.query_candidates(
            destination,
            filters,
            dest_h3=dest_h3,
            primary_mode=primary_mode,
            limit=limit,
        )


def _attach_custom_pin_routes(
    service: SpatialSearchService,
    offers: Sequence,
    office_pin: tuple[str, float, float],
    radius_m: int,
) -> tuple:
    """Filter rooms within ``radius_m`` of a custom office pin and attach H3-cached commute routes."""
    from datetime import datetime, timezone

    label, dest_lat, dest_lon = office_pin
    dest = DestinationPin(
        label=label,
        lat=dest_lat,
        lon=dest_lon,
        modes=(TravelMode.RIDE_HAILING, TravelMode.MOTORCYCLE),
    )
    dest_h3 = latlng_to_res9_cell(dest_lat, dest_lon)
    now = datetime.now(timezone.utc)
    routed = []
    for bundle in offers:
        loc = bundle.location
        if loc is None or loc.lat is None or loc.lon is None:
            continue
        dist_km = haversine_km(loc.lat, loc.lon, dest_lat, dest_lon)
        if dist_km * 1000.0 > radius_m:
            continue
        origin_h3 = latlng_to_res9_cell(loc.lat, loc.lon)
        mode_routes = {}
        for mode in dest.modes:
            cached = service.route_cache.get_many((origin_h3,), dest_h3, mode).get(origin_h3)
            if cached is None:
                computed = service.osrm_client.route_cells(
                    ((origin_h3, loc.lat, loc.lon),),
                    dest_h3=dest_h3,
                    dest_lat=dest_lat,
                    dest_lon=dest_lon,
                    mode=mode,
                )[origin_h3]
                service.route_cache.put_many((computed,))
                cached = computed
            mode_routes[mode] = cached
        routed.append(
            attach_office_routes(
                bundle,
                dest,
                mode_routes,
                retrieved_at=now,
                straight_line_km=round(dist_km, 2),
            )
        )
    return tuple(routed)


def create_app(*, offline: bool = True, store: Store | None = None, token: str | None = None,
               hosts: Sequence[str] | None = LOOPBACK_HOSTS, listings: Path | None = None,
               spatial_service: SpatialSearchService | None = None,
               spatial_catalog: SpatialCatalog | None = None) -> FastAPI:
    """``token`` null disables import and review. ``hosts`` null accepts any Host header."""
    app = FastAPI(title='Kost Compass', docs_url=None, redoc_url=None, openapi_url=None)
    app.state.kost = load_state(offline, store, listings)
    app.state.token = token
    active_spatial = spatial_service or SpatialSearchService(
        spatial_catalog if spatial_catalog is not None else _LiveStateSpatialCatalog(app.state.kost)
    )
    app.state.spatial_service = active_spatial
    app.mount('/static', StaticFiles(directory=_HERE / 'static'), name='static')
    app.include_router(router)
    app.include_router(create_spatial_router(active_spatial, default_data_kind=app.state.kost.data_kind))

    @app.middleware('http')
    async def secure(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(_HEADERS)
        return response

    if hosts is not None:
        # Stops another web page from reaching the loopback server under its own host name.
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))

    def error(request: Request, status: int, code: str, fields=()) -> Response:
        payload = body(code, fields)
        if request.url.path.startswith('/api/'):
            return JSONResponse(payload, status_code=status)
        return templates.TemplateResponse(request, 'error.html', {
            'error': payload['error'], 'pages': _PAGES, 'synthetic': app.state.kost.data_kind == 'synthetic',
        }, status_code=status)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return error(request, exc.status, exc.code, exc.fields)

    @app.exception_handler(ContractError)
    async def contract_error(request: Request, exc: ContractError):
        return error(request, 422, 'invalid_request', exc.errors)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code = {404: 'not_found', 405: 'method_not_allowed'}.get(exc.status_code, 'invalid_request')
        return error(request, exc.status_code, code)

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def query_error(request: Request, exc: RequestValidationError):
        return error(request, 422, 'invalid_request')

    @app.get('/health')
    def health() -> dict:
        state: AppState = app.state.kost
        return {'status': 'ok', 'version': _version(), 'offline': state.offline, 'data_kind': state.data_kind,
                'ready': True, 'mode': 'demo' if state.offline else 'local'}

    @app.get('/')
    def compare_page(request: Request) -> Response:
        page = _Page(request, 'bandingkan')
        counts = {
            'eligible': len(page.result.eligible) + (0 if page.real else len(page.result.unranked)),
            'review': len(page.result.review) + (len(page.result.unranked) if page.real else 0), 'excluded': len(page.result.excluded),
        }
        shown = present.assessments(page.result)
        view = page.last('lihat')
        if view in counts:
            shown = {'eligible': page.result.eligible, 'review': (*page.result.unranked, *page.result.review),
                     'excluded': page.result.excluded}[view]
        matching = len(shown)
        more = page.last('tampil')
        if page.real:
            shown = shown[:min(int(more), 500) if more.isdecimal() and len(more) < 5 else _SHOWN]
        return page.render('compare.html', rows=present.rows(page.result, page.offers, page.scenario, shown),
                           counts=counts, view=view, matching=matching, next_count=len(shown) + _SHOWN,
                           verdict=present.verdict(page.result, page.scenario),
                           strip=present.attendance(page.shortlist(), page.scenario) if page.travels else [],
                           places=present.locations(page.result, page.offers, shown),
                           show_pareto=page.last('pareto') == '1', dominated=present.pareto(page.result))

    @app.get('/banding')
    def side_by_side(request: Request) -> Response:
        page = _Page(request, 'bandingkan')
        wanted = list(dict.fromkeys(v for k, v in page.pairs if k == 'pilih'))
        chosen = [r for r in _rows(page) if r['id'] in wanted]
        return page.render('side.html', rows=chosen[:3], too_few=len(chosen) < 2, too_many=len(chosen) > 3)

    @app.get('/biaya')
    def cost_page(request: Request) -> Response:
        page = _Page(request, 'biaya')
        offer_id = page.chosen()
        if offer_id is None:
            return page.render('cost.html', item=None, offer_id=None)
        item = next(a for a in present.assessments(page.result) if a.offer_id == offer_id)
        fare = item.commute.roundtrip_cost_idr
        return page.render(
            'cost.html', offer_id=offer_id, item=item, name=present.offer_name(page.offers[offer_id]),
            row=_row(page, offer_id),
            columns=present.breakdown(item, page.travels), promos=present.promo_notes(page.offers[offer_id]),
            ordinary=present.line_views(
                [n for n in item.ordinary_lines if page.travels or n.category != 'travel'], page.scenario, fare),
            signing=present.line_views(item.signing_lines, page.scenario),
            editable=present.editable_costs(item, page.scenario), missing=present.missing_items(item))

    @app.get('/perubahan')
    def change_page(request: Request) -> Response:
        page = _Page(request, 'perubahan')
        if not page.travels:
            return page.render('no_travel.html')
        offers = page.shortlist()
        result = compare_offers(offers, page.scenario)
        view = present.changes(offers, page.scenario, result)
        unknown = [(a, present.editable_costs(a, page.scenario)) for a in present.assessments(result)]
        previous = page.last('sebelum')
        return page.render(
            'changes.html', view=view, result=result,
            rows=present.rows(result, page.offers, page.scenario),
            previous=int(previous) if previous.isdecimal() and int(previous) in present.DAYS
            and int(previous) != page.scenario.office_days_per_month else None,
            editable=[] if page.real else [(a.offer_id, costs) for a, costs in unknown if costs])

    @app.get('/bukti')
    def evidence_page(request: Request) -> Response:
        page = _Page(request, 'bukti')
        offer_id = page.chosen()
        if offer_id is None:
            return page.render('evidence.html', item=None, offer_id=None)
        item = next(a for a in present.assessments(page.result) if a.offer_id == offer_id)
        offer = page.offers[offer_id]
        return page.render('evidence.html', offer_id=offer_id, item=item, name=present.offer_name(offer),
                           row=_row(page, offer_id),
                           view=present.evidence(offer, item, page.scenario))

    @app.get('/ekspor.json')
    def export(request: Request) -> Response:
        """The comparison as ``compare`` writes it: no listing text, routes or source links."""
        page = _Page(request, 'bandingkan')
        if page.errors:
            return JSONResponse({'error': {'code': 'invalid_request', 'fields': page.errors}}, status_code=422)
        return Response(page.result.to_json(), media_type='application/json', headers={
            'Content-Disposition': 'attachment; filename="perbandingan-kost.json"'})

    return app
