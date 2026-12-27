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

    listings = args.listings
    if args.dataset is not None:
        from .pipeline import DataPaths, published_listings_path

        listings = published_listings_path(DataPaths.resolve(args.dataset))
    if not listings.is_file():
        raise ValueError(f'no listings at {listings}; use "demo" for the invented example')
    start('127.0.0.1', args.port, False, listings)


def _pipeline(args: argparse.Namespace) -> None:
    from .pipeline import (
        DataPaths, RunLedger, clean_run, collect_source, import_raw, parse_run, publish_latest,
        published_listings_path, run_pipeline, status_report,
    )

    paths = DataPaths.resolve(args.data_root)
    paths.ensure()
    with RunLedger(paths.ledger_path) as ledger:
        command = args.pipeline_command
        if command == 'run':
            result = run_pipeline(paths, ledger, args.file, source_id=args.source, format=args.format)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            print(f'Published listings: {published_listings_path(paths)}', flush=True)
            return
        if command == 'collect':
            from .ingest.connector import Bounds

            bounds = Bounds(regions=('jakarta-selatan',), max_pages=args.max_pages,
                            max_requests=args.max_requests, max_bytes=args.max_bytes,
                            max_seconds=args.max_seconds, min_delay_seconds=args.min_delay)
            run = collect_source(paths, ledger, source_id=args.source, bounds=bounds)
            print(json.dumps(run.to_dict(), ensure_ascii=False, indent=2))
            print(f'Next: kost-compass pipeline parse --run {run.run_id}', flush=True)
            return
        if command == 'import-raw':
            run = import_raw(paths, ledger, args.file, source_id=args.source, format=args.format)
            print(json.dumps(run.to_dict(), ensure_ascii=False, indent=2))
            print(f'Next: kost-compass pipeline parse --run {run.run_id}', flush=True)
            return
        if command == 'parse':
            run = parse_run(paths, ledger, args.pipeline_run)
            print(json.dumps(run.to_dict(), ensure_ascii=False, indent=2))
            print(f'Next: kost-compass pipeline clean --run {run.run_id}', flush=True)
            return
        if command == 'clean':
            run = clean_run(paths, ledger, args.pipeline_run)
            print(json.dumps(run.to_dict(), ensure_ascii=False, indent=2))
            version = (run.artifact or '').rsplit('/', 1)[-1]
            print(f'Next: kost-compass pipeline publish --dataset {version}', flush=True)
            return
        if command == 'publish':
            pointer = publish_latest(paths, ledger, dataset_version=args.dataset, clean_run_id=args.clean_run)
            print(json.dumps(pointer, ensure_ascii=False, indent=2))
            print(f'Published listings: {published_listings_path(paths)}', flush=True)
            return
        print(json.dumps(status_report(paths, ledger, limit=args.limit), ensure_ascii=False, indent=2))


def _refresh(args: argparse.Namespace) -> None:
    from .refresh import refresh
    from .warehouse import connect_warehouse

    with connect_warehouse(args.dsn) as conn:
        refresh(conn, sources=args.source, dsn=args.dsn, max_pages=args.max_pages, max_listings=args.max_listings)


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

    app = sub.add_parser('app', help='Serve the comparison app with collected listings on this computer')
    app.add_argument('--listings', type=Path, default=Path('var/private/listings.jsonl'),
                     help='Listing rows as JSON lines (default: %(default)s)')
    app.add_argument('--dataset', type=Path, default=None,
                     help='Pipeline data root; serve the current published snapshot instead')
    app.add_argument('--port', type=_port, default=8000, help='Loopback port (default: %(default)s)')
    app.set_defaults(run=_app)

    pipeline = sub.add_parser('pipeline', help='Run production data pipeline stages')
    pipeline.add_argument('--data-root', type=Path, default=None,
                          help='Pipeline data folder (default: KOST_DATA_ROOT or var/data)')
    pipeline.set_defaults(run=_pipeline)
    commands = pipeline.add_subparsers(dest='pipeline_command', required=True)

    run = commands.add_parser('run', help='Run import-raw, parse, clean and publish in order')
    run.add_argument('--file', type=Path, required=True)
    run.add_argument('--source', required=True, help='Source identifier, for example mamikos')
    run.add_argument('--format', default='listings-jsonl', help='Capture format (default: %(default)s)')

    collect = commands.add_parser('collect', help='Fetch one configured source into raw captures')
    collect.add_argument('--source', required=True, help='Configured source ID, for example infokost')
    collect.add_argument('--max-pages', type=int, default=1)
    collect.add_argument('--max-requests', type=int, default=25)
    collect.add_argument('--max-bytes', type=int, default=4_000_000)
    collect.add_argument('--max-seconds', type=float, default=120.0)
    collect.add_argument('--min-delay', type=float, default=10.0)

    import_raw = commands.add_parser('import-raw', help='Store a file as an immutable raw capture')
    import_raw.add_argument('--file', type=Path, required=True)
    import_raw.add_argument('--source', required=True, help='Source identifier, for example mamikos')
    import_raw.add_argument('--format', default='listings-jsonl', help='Capture format (default: %(default)s)')

    parse = commands.add_parser('parse', help='Parse a raw import run into staging rows')
    parse.add_argument('--run', dest='pipeline_run', required=True, help='Raw import run ID')

    clean = commands.add_parser('clean', help='Validate staged rows into a clean dataset')
    clean.add_argument('--run', dest='pipeline_run', required=True, help='Parse run ID')

    publish = commands.add_parser('publish', help='Publish a clean dataset and move current pointer')
    publish.add_argument('--dataset', help='Clean dataset version (default: latest clean run)')
    publish.add_argument('--clean-run', help='Clean run ID to publish')

    status = commands.add_parser('status', help='Show recent runs and the current publication')
    status.add_argument('--limit', type=int, default=20)

    refresh = sub.add_parser('refresh', help='Collect sources, then rebuild and check the warehouse')
    refresh.add_argument('--dsn', default=None, help='PostgreSQL DSN (default: KOST_DATABASE_URL)')
    refresh.add_argument('--source', action='append', default=[], help='Source to collect first; repeat for several')
    refresh.add_argument('--max-pages', type=int, default=1, help='Result pages per source')
    refresh.add_argument('--max-listings', type=int, default=30, help='Listings per source')
    refresh.set_defaults(run=_refresh)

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
