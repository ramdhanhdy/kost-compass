"""Local Indonesian comparison app. docs/CONTRACTS.md, section 8.

Importing this package needs no optional dependency; ``start`` does.
"""

from __future__ import annotations

import os

__all__ = ['start']

_INSTALL = 'The web app needs extra packages. Install them with: python -m pip install -e ".[web]"'
_TOKEN_ENV = 'KOST_LOCAL_TOKEN'


def start(host: str, port: int, offline: bool, *, warehouse: bool = False, dsn: str | None = None) -> None:
    """Serve the app until interrupted. Offline uses the invented demo offers in memory,
    ``warehouse`` the published offers in PostGIS.

    Import and review are disabled unless the caller sets ``KOST_LOCAL_TOKEN`` and ``host`` is
    loopback. The token is kept in memory and never printed or logged.
    """
    try:
        import uvicorn

        from .app import LOOPBACK_HOSTS, create_app
    except ImportError as error:
        raise ImportError(f'{_INSTALL} ({error.name} is missing)') from error

    local = host in LOOPBACK_HOSTS
    token = (os.environ.get(_TOKEN_ENV) or None) if local else None
    options: dict = {}
    if warehouse:
        from ..routing.service import OsrmTableClient, PostgresHexRouteCache
        from .spatial import PostGISSpatialCatalog, SpatialSearchService
        from .warehouse import LiveConnection, PublishedOffers

        conn = LiveConnection(dsn)
        options = {'published': PublishedOffers(conn), 'spatial_service': SpatialSearchService(
            PostGISSpatialCatalog(conn), route_cache=PostgresHexRouteCache(conn),
            osrm_client=OsrmTableClient(os.environ.get('KOST_OSRM_BASE_URL') or None))}
    app = create_app(offline=offline, token=token, hosts=LOOPBACK_HOSTS if local else None, **options)
    shown = f'[{host}]' if ':' in host else host
    print(f'Kost Compass berjalan di http://{shown}:{port}/', flush=True)
    if warehouse:
        print(f'{len(app.state.kost.offers)} iklan asli dari gudang data.', flush=True)
    elif offline:
        print('Mode luring: data simulasi, tanpa panggilan keluar.', flush=True)
    if token:
        print(f'Impor dan tinjauan aktif: kirim nilai {_TOKEN_ENV} di header X-Kost-Token.', flush=True)
    elif local:
        print(f'Impor dan tinjauan dimatikan. Untuk mengaktifkan, setel {_TOKEN_ENV} lalu mulai ulang.', flush=True)
    else:
        print('Alamat bukan loopback: impor dan tinjauan dimatikan.', flush=True)
    print('Tekan Ctrl+C untuk berhenti.', flush=True)
    uvicorn.run(app, host=host, port=port, log_level='warning')
