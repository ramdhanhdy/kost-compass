"""Dagster assets for the weekly refresh. The work itself is in ``kost_compass``.

Run with: dagster dev -m orchestration.definitions
"""

import json
import os
from urllib.request import Request, urlopen

import dagster as dg

from kost_compass.places import find_places, read_reviews
from kost_compass.refresh import FETCHED_SOURCES, MARTS, PLACES, STAGING, cities_of, collect, dbt, enrich
from kost_compass.release import release
from kost_compass.warehouse import connect_warehouse

MAX_PAGES, MAX_LISTINGS = 40, 500  # per city; the largest so far had 281 ads
SKIPPED = frozenset(os.environ.get('KOST_SKIP_SOURCES', '').split(','))


def _source_asset(source_id: str) -> dg.AssetsDefinition:
    @dg.asset(name=f'raw_{source_id}_captures', group_name='ingestion', pool=source_id)
    def captures(context: dg.AssetExecutionContext) -> list[dict]:
        results = []
        if source_id in SKIPPED:
            context.log.info('%s is not collected here', source_id)
            return results
        with connect_warehouse(None) as conn:
            for city in cities_of(source_id):
                results.append(collect(conn, source_id, city=city, max_pages=MAX_PAGES, max_listings=MAX_LISTINGS))
                context.log.info(str(results[-1]))
                if 'stopped' in results[-1]:  # one refusing site must not hold back the others
                    context.log.warning('%s stopped: %s', source_id, results[-1]['stopped'])
                    break
        return results

    return captures


sources = [_source_asset(source_id) for source_id in FETCHED_SOURCES]


@dg.asset(deps=sources, group_name='transform')
def staging() -> str:
    return dbt(STAGING)


@dg.asset(deps=[staging], group_name='evidence')
def evidence() -> dict:
    with connect_warehouse(None) as conn:
        return enrich(conn)


@dg.asset(deps=[evidence], group_name='transform')
def marts() -> str:
    """Fails, keeping the site as it is, when a publication check fails."""
    return dbt(MARTS)


@dg.asset(deps=[marts], group_name='places')
def places(context: dg.AssetExecutionContext) -> dict:
    """Ratings and reviews. Kosts asked about lately are skipped, so a weekly run mostly looks up new ones."""
    with connect_warehouse(None) as conn:
        found = find_places(conn, max_usd=float(os.environ.get('KOST_PLACES_MAX_USD', '3')), say=context.log.info)
        return found | {'reviews': read_reviews(conn, say=context.log.warning)} | {'dbt': dbt(PLACES)}


@dg.asset(deps=[places], group_name='serving')
def site(context: dg.AssetExecutionContext) -> dict:
    with connect_warehouse(None) as conn:
        counts = release(conn)
    context.log.info(str(counts))
    tell(f"Kost Compass sudah diperbarui: {counts['buildings']} kost (sebelumnya {counts['before']}).")
    return counts


def tell(text: str) -> None:
    """A Telegram message, when a bot is configured."""
    token, chat = os.environ.get('KOST_TELEGRAM_TOKEN'), os.environ.get('KOST_TELEGRAM_CHAT')
    if token and chat:
        urlopen(Request(f'https://api.telegram.org/bot{token}/sendMessage', data=json.dumps({'chat_id': chat, 'text': text[:3500]}).encode(),
                        headers={'Content-Type': 'application/json'}), timeout=30).close()


@dg.run_failure_sensor(name='tell_failure', default_status=dg.DefaultSensorStatus.RUNNING)
def tell_failure(context: dg.RunFailureSensorContext) -> None:
    steps = [f'{e.step_key}: {e.event_specific_data.error.cause or e.event_specific_data.error}'[:900] for e in context.get_step_failure_events()]
    tell('Pembaruan Kost Compass gagal; situs tetap memakai data lama.\n\n' + ('\n'.join(steps) or context.failure_event.message or ''))


weekly_job = dg.define_asset_job('weekly_refresh', selection=dg.AssetSelection.all())
defs = dg.Definitions(
    assets=[*sources, staging, evidence, marts, places, site], jobs=[weekly_job], sensors=[tell_failure],
    schedules=[dg.ScheduleDefinition(name='weekly', job=weekly_job, cron_schedule='0 2 * * 1', execution_timezone='Asia/Jakarta',
                                     default_status=dg.DefaultScheduleStatus.RUNNING)])
