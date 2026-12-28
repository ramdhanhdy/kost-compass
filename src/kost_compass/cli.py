"""Command-line interface for Kost Compass."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _compare(args: argparse.Namespace) -> None:
    from .contracts import DataKind, Scenario, parse_offers
    from .decision import compare_offers

    offers = parse_offers(args.input.read_text(encoding='utf-8-sig'))
    scenario = Scenario.from_json(args.scenario.read_text(encoding='utf-8-sig'))
    result = compare_offers(offers, scenario)
    text = json.dumps(result.to_dict(), ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding='utf-8', newline='\n')
    if result.data_kind == DataKind.SYNTHETIC:
        print('Simulated data.')
    counts = ', '.join(f'{name} {len(getattr(result, name))}'
                       for name in ('eligible', 'unranked', 'review', 'excluded'))
    print(f'{counts}. Written to {args.output}')


def _demo(args: argparse.Namespace) -> None:
    from .web import start

    start('127.0.0.1', args.port, args.offline)


def _app(args: argparse.Namespace) -> None:
    from .web import start

    start('127.0.0.1', args.port, False, warehouse=True, dsn=args.dsn)


def _refresh(args: argparse.Namespace) -> None:
    from .ingest.connectors.registry import CITIES
    from .refresh import refresh
    from .warehouse import connect_warehouse

    with connect_warehouse(args.dsn) as conn:
        refresh(conn, sources=args.source, cities=args.city or CITIES[:1], dsn=args.dsn, max_pages=args.max_pages, max_listings=args.max_listings)


def _benchmark(args: argparse.Namespace) -> None:
    from .warehouse import connect_warehouse

    with connect_warehouse(args.dsn) as conn:
        for mart in ('fct_benchmark_acquisition', 'fct_benchmark_providers'):
            cursor = conn.execute(f'SELECT * FROM marts.{mart} ORDER BY 1, 2, 3')
            names = [column.name for column in cursor.description]
            print(json.dumps({mart: [dict(zip(names, row)) for row in cursor.fetchall()]},
                             default=str, ensure_ascii=False, indent=2))


def _publish(args: argparse.Namespace) -> None:
    from .publish import publish
    from .warehouse import connect_warehouse

    with connect_warehouse(args.dsn) as conn:
        print(json.dumps(publish(conn, args.out)))


def _places(args: argparse.Namespace) -> None:
    from .places import find_places, read_reviews, reread_answers
    from .refresh import PLACES, dbt
    from .warehouse import connect_warehouse

    with connect_warehouse(args.dsn) as conn:
        print(json.dumps(reread_answers(conn) if args.reread else find_places(conn, max_usd=args.max_usd, limit=args.limit)))
        print(json.dumps({'read by the model': read_reviews(conn)}))
    print(dbt(PLACES, dsn=args.dsn))


def _warehouse(args: argparse.Namespace) -> None:
    from .warehouse import (
        LocalBlobStore,
        bootstrap_warehouse,
        connect_warehouse,
        load_captures,
        render_warehouse_ddl,
    )

    command = args.warehouse_command
    if command == 'render-ddl':
        ddl = render_warehouse_ddl()
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(ddl, encoding='utf-8', newline='\n')
            print(f'Warehouse DDL written to {args.output}')
        else:
            print(ddl)
        return
    with connect_warehouse(args.dsn) as conn:
        if command == 'bootstrap':
            bootstrap_warehouse(conn)
            print('PostGIS warehouse schemas and tables initialized.')
            return
        if command == 'load-osm':
            from .warehouse.osm import load_osm

            print(json.dumps(load_osm(conn, args.folder, refresh=args.refresh)))
            return
        if command == 'reread':
            from .ingest.reread import reread_captures

            print(json.dumps(reread_captures(conn, LocalBlobStore(args.lake))))
            return
        if command == 'load-saved':
            from .ingest.saved_pages import saved_captures
            from .warehouse import CAPTURE_SOURCES

            blobs = LocalBlobStore(args.lake)
            for source_id in CAPTURE_SOURCES:
                found = list(saved_captures(args.folder / source_id, source_id, blobs, run_id=args.run_id))
                rows = [row for _, row in found if isinstance(row, dict)]
                loaded = load_captures(conn, source_id, rows)
                rooms = sum(len(row['extracted_json']['rooms']) for row in rows)
                print(f'{source_id}: {len(rows)} pages, {rooms} rooms, {loaded} new')
                for page, reason in found:
                    if isinstance(reason, str):
                        print(f'  skipped {page.name}: {reason}')
            return


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError('must be between 1 and 65535')
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='kost-compass')
    sub = parser.add_subparsers(dest='command', required=True)

    compare = sub.add_parser('compare', help='Compare offers for one renter scenario')
    compare.add_argument('--input', type=Path, required=True, help='Offers as JSON lines')
    compare.add_argument('--scenario', type=Path, required=True, help='Scenario JSON')
    compare.add_argument('--output', type=Path, required=True, help='Result JSON to write')
    compare.set_defaults(run=_compare)

    demo = sub.add_parser('demo', help='Serve the simulated-data comparison app on this computer')
    demo.add_argument('--offline', action='store_true', required=True, help='Use the demo files only')
    demo.add_argument('--port', type=_port, default=8000, help='Loopback port (default: %(default)s)')
    demo.set_defaults(run=_demo)

    app = sub.add_parser('app', help='Serve the comparison app over the warehouse on this computer')
    app.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    app.add_argument('--port', type=_port, default=8000, help='Loopback port (default: %(default)s)')
    app.set_defaults(run=_app)

    refresh = sub.add_parser('refresh', help='Collect sources, then rebuild and check the warehouse')
    refresh.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    refresh.add_argument('--source', action='append', default=[], help='Source to collect first; repeat for several')
    refresh.add_argument('--city', action='append', help='jakarta-selatan (default), jakarta-pusat, jakarta-timur, jakarta-barat or jakarta-utara; repeat for several')
    refresh.add_argument('--max-pages', type=int, default=1, help='Result pages per source')
    refresh.add_argument('--max-listings', type=int, default=30, help='Listings per source')
    refresh.set_defaults(run=_refresh)

    benchmark = sub.add_parser('benchmark', help='Show how each page source and text reader performed')
    benchmark.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    benchmark.set_defaults(run=_benchmark)

    places = sub.add_parser('places', help='Look kosts up on Google Maps through search services and read their reviews')
    places.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    places.add_argument('--max-usd', type=float, default=0.5, help='Most to spend on paid searches (default: %(default)s)')
    places.add_argument('--limit', type=int, default=None, help='Kosts per service')
    places.add_argument('--reread', action='store_true', help='Read the stored answers again; asks and pays nothing')
    places.set_defaults(run=_places)

    publish = sub.add_parser('publish', help='Write the checked offers as the file the public app reads')
    publish.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    publish.add_argument('--out', type=Path, default=Path('app/public/listings.json'))
    publish.set_defaults(run=_publish)

    warehouse = sub.add_parser('warehouse', help='Manage PostGIS warehouse DDL and raw data loaders')
    warehouse.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    warehouse.set_defaults(run=_warehouse)
    wh_commands = warehouse.add_subparsers(dest='warehouse_command', required=True)

    render_ddl = wh_commands.add_parser('render-ddl', help='Render idempotent PostGIS warehouse DDL')
    render_ddl.add_argument('--output', type=Path, default=None, help='Optional SQL file to write')

    wh_commands.add_parser('bootstrap', help='Create PostGIS extension, schemas, and raw/cache tables')

    osm = wh_commands.add_parser('load-osm', help='Load district borders, transit stops and places from OpenStreetMap')
    osm.add_argument('--folder', type=Path, default=Path('var/lake/gis'), help='Where downloads are kept')
    osm.add_argument('--refresh', action='store_true', help='Download again')

    reread = wh_commands.add_parser('reread', help='Read stored pages again after the site readers change')
    reread.add_argument('--lake', type=Path, default=Path('var/lake/raw/blobs'))

    saved = wh_commands.add_parser('load-saved', help='Load saved listing pages into raw.<source>_captures')
    saved.add_argument('folder', type=Path, help='Folder with one subfolder of pages per source')
    saved.add_argument('--run-id', default='saved-pages')
    saved.add_argument('--lake', type=Path, default=Path('var/lake/raw/blobs'))

    args = parser.parse_args(argv)
    try:
        args.run(args)
        return 0
    except (ValueError, OSError, ImportError) as error:
        parser.error(str(error))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
