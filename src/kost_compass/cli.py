"""Small, reproducible command-line interface."""

import argparse
import json
from pathlib import Path

from .ranking import assess_listing, validate_constraints


def _rank(args: argparse.Namespace) -> None:
    validate_constraints((args.target_lat, args.target_lon), args.budget, args.max_distance)
    data = json.loads(args.input.read_text())
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError('Input must be a JSON array of listing objects')
    rows = [assess_listing(row, (args.target_lat, args.target_lon), args.budget, args.max_distance)
            for row in data]
    priority = {'within_budget': 0, 'unknown': 1, 'over_budget': 2}
    rows.sort(key=lambda row: (priority[row['budget_status']],
                              row['distance_km'] if row['distance_km'] is not None else float('inf')))
    print(json.dumps({'count': len(rows), 'budget_idr': args.budget,
                      'target': [args.target_lat, args.target_lon], 'rows': rows},
                     ensure_ascii=False, indent=2, allow_nan=False))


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

    if not args.listings.is_file():
        raise ValueError(f'no listings at {args.listings}; use "demo" for the invented example')
    start('127.0.0.1', args.port, False, args.listings)


def _evaluate(args: argparse.Namespace) -> None:
    from .contracts import ReplayMissError
    from .evaluation import run_manifest

    try:
        report = run_manifest(args.manifest, offline=args.offline, output_dir=args.output_dir)
    except ReplayMissError as error:
        raise ValueError(f'No stored result to replay: {error}') from error
    print(report.label)
    for metric in report.metrics:
        if metric.value is None:
            print(f'  {metric.name}: unavailable ({metric.unavailable_reason})')
        else:
            count = '' if metric.numerator is None else f' ({metric.numerator}/{metric.denominator})'
            print(f'  {metric.name}: {metric.value} {metric.unit}{count}')
    if args.output_dir is None:
        print('No files written. Add --output-dir to save the report, tables and charts.')
    else:
        print(f'Report, tables and charts written to {args.output_dir}')


def _port(text: str) -> int:
    port = int(text)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError('must be between 1 and 65535')
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='kost-compass')
    sub = parser.add_subparsers(dest='command', required=True)

    rank = sub.add_parser('rank', help='Calculate exact monthly budget flags and straight-line distances')
    rank.add_argument('--input', type=Path, required=True)
    rank.add_argument('--target-lat', type=float, required=True)
    rank.add_argument('--target-lon', type=float, required=True)
    rank.add_argument('--budget', type=int, required=True)
    rank.add_argument('--max-distance', type=float)
    rank.set_defaults(run=_rank)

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
    app.add_argument('--port', type=_port, default=8000, help='Loopback port (default: %(default)s)')
    app.set_defaults(run=_app)

    evaluate = sub.add_parser('evaluate', help='Replay a stored evaluation')
    evaluate.add_argument('--manifest', type=Path, required=True)
    evaluate.add_argument('--offline', action='store_true', required=True, help='Use stored results only')
    evaluate.add_argument('--output-dir', type=Path, help='Folder for the report, tables and charts')
    evaluate.set_defaults(run=_evaluate)

    args = parser.parse_args(argv)
    try:
        args.run(args)
        return 0
    except (ValueError, OSError, ImportError) as error:
        parser.error(str(error))
        return 2
