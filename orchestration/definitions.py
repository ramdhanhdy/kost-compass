"""Dagster assets for one warehouse refresh. The work itself is in ``kost_compass.refresh``.

Run with: dagster dev -m orchestration.definitions
"""

from __future__ import annotations

import dagster as dg

from kost_compass.refresh import FETCHED_SOURCES, MARTS, STAGING, collect, dbt, enrich
from kost_compass.warehouse import connect_warehouse


def _source_asset(source_id: str) -> dg.AssetsDefinition:
    @dg.asset(name=f'raw_{source_id}_captures', group_name='ingestion', pool=source_id)
    def captures(context: dg.AssetExecutionContext) -> dict:
        with connect_warehouse(None) as conn:
            result = collect(conn, source_id, max_pages=3, max_listings=60)
        if 'stopped' in result:  # one refusing site must not hold back the others
            context.log.warning('%s stopped: %s', source_id, result['stopped'])
        return result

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
    """Fails, keeping the previous alert visible, when a publication check fails."""
    return dbt(MARTS)


refresh_job = dg.define_asset_job('refresh_warehouse', selection=dg.AssetSelection.all())
defs = dg.Definitions(
    assets=[*sources, staging, evidence, marts], jobs=[refresh_job],
    schedules=[dg.ScheduleDefinition(name='daily_refresh', job=refresh_job, cron_schedule='0 2 * * *',
                                     execution_timezone='Asia/Jakarta')])
