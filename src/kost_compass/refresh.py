"""One warehouse refresh: collect pages, stage them, read their text, build and check the marts.

Each step can run alone; Dagster and ``kost-compass refresh`` call the same functions.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from .contracts import RedactedText
from .evidence.router import EvidenceRouter, TaskRouteConfig
from .ingest.connector import Bounds, FetchFailed, SchemaDrift, StopSource
from .ingest.connectors import CustomHttpBackend, RegistrySourceCollector, RequestsTransport, unpacker_for
from .ingest.connectors.protocol import iter_captures
from .ingest.connectors.registry import CITIES, get_source_spec
from .ingest.policy import default_policies
from .warehouse import DEFAULT_DATABASE_URL, LocalBlobStore, load_captures, load_evidence_runs
from .warehouse.schema import resolve_capture_table

ROOT = Path(__file__).resolve().parents[2]
LAKE = Path('var/lake/raw/blobs')
# Mamikos answers plain requests with a browser check, so it is loaded from saved pages only.
FETCHED_SOURCES = ('rukita', 'cove', 'pinhome', 'infokost', 'sewakost')
KEEP_DAYS = 7  # a page this recent is not asked for again
OUTDATED_DAYS, OUTDATED_ROW = 730, 30  # as ``outdated_ad_days`` in dbt; so many old ads in a row end a site that lists new ones first
STAGING = ('build', '--select', 'active_provider_routing', 'staging', '--indirect-selection', 'cautious')
PLACES = ('build', '--select', 'int_places__matched', 'fct_kost_ratings', 'fct_survey_checks')
MARTS = ('build', '--select', 'snapshots', 'intermediate', 'marts', '--indirect-selection', 'cautious')


def _recent(conn: Any, source_id: str) -> set[str]:
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT canonical_url FROM {resolve_capture_table(source_id)} WHERE fetched_at > now() - %s * interval '1 day'", (KEEP_DAYS,))
        found = {url for url, in cursor.fetchall()}
    conn.commit()  # a long collection must not sit inside one transaction
    return found


def cities_of(source_id: str, cities: Sequence[str] = CITIES) -> Sequence[str]:
    """A site without results per city is read once."""
    return cities if get_source_spec(source_id).cities else CITIES[:1]


def collect(conn: Any, source_id: str, *, city: str = CITIES[0], max_pages: int = 1, max_listings: int = 30, lake: Path = LAKE) -> dict[str, Any]:
    """Fetch one source within its bounds, storing each page as it arrives. A refusal by the site ends that source only."""
    spec = get_source_spec(source_id)
    bounds = Bounds(regions=(city,), max_pages=max_pages, max_requests=2 * max_listings + max_pages,
                    max_bytes=400_000_000, max_seconds=max(3600, (max_listings + max_pages) * (spec.min_delay_seconds + 10)), min_delay_seconds=spec.min_delay_seconds)
    backend = CustomHttpBackend(transport=RequestsTransport(), bounds=bounds, allowed_domains=spec.allowed_domains,
                                source_id=source_id, get_policy=default_policies().get)
    run_id = f'{source_id}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}'
    pages, old, ended, stopped = 0, 0, None, None
    oldest = f'{datetime.now(timezone.utc) - timedelta(days=OUTDATED_DAYS):%Y-%m-%d}'
    try:
        for row in iter_captures(RegistrySourceCollector(source_id, city=city), backend, LocalBlobStore(lake),
                                 unpacker_for(source_id), bounds, run_id=run_id, skip=_recent(conn, source_id)):
            pages += load_captures(conn, source_id, [row])
            changed_on = row['extracted_json']['building'].get('changed_on')
            old = old + 1 if changed_on and changed_on < oldest else 0
            if spec.newest_first and old >= OUTDATED_ROW:
                ended = 'only outdated ads follow'
                break
            if pages >= max_listings:
                ended = f'limit of {max_listings} pages reached'
                break
    except (StopSource, FetchFailed, SchemaDrift) as error:
        stopped = str(error)
    result = {'source': source_id, 'city': city if spec.cities else None, 'pages': pages} | ({'ended': ended} if ended else {})
    return result | ({'stopped': stopped} if stopped else {})


def dbt(args: Sequence[str], *, dsn: str | None = None, project: Path = ROOT / 'transform') -> str:
    """Run dbt against the same database as the rest of the refresh."""
    found = Path(sys.executable).with_name('dbt.exe' if os.name == 'nt' else 'dbt')
    command = str(found) if found.exists() else shutil.which('dbt')
    if command is None:
        raise OSError('dbt is not installed; install the "pipeline" extra')
    url = urlsplit(dsn or os.environ.get('KOST_DATABASE_URL') or DEFAULT_DATABASE_URL)
    env = os.environ | {'KOST_DB_HOST': url.hostname or '127.0.0.1', 'KOST_DB_PORT': str(url.port or 5432),
                        'KOST_DB_USER': unquote(url.username or ''), 'KOST_DB_PASSWORD': unquote(url.password or ''),
                        'KOST_DB_NAME': url.path.lstrip('/')}
    done = subprocess.run([command, '--no-use-colors', *args, '--project-dir', str(project), '--profiles-dir', str(project)],
                          capture_output=True, text=True, encoding='utf-8', errors='replace', env=env)
    if done.returncode:
        raise OSError(f'dbt {args[0]} failed:\n' + '\n'.join(done.stdout.splitlines()[-40:]))
    return next((line for line in reversed(done.stdout.splitlines()) if 'Done.' in line), '')


def enrich(conn: Any, *, router: EvidenceRouter | None = None) -> dict[str, int]:
    """Read every queued ad text once. A text already read by the current rules is never queued."""
    with conn.cursor() as cursor:
        cursor.execute('SELECT text_sha256, redacted_text FROM staging.int_enrichment_queue ORDER BY text_sha256')
        queue = cursor.fetchall()
    texts = [RedactedText(text_id=f'txt-{digest[7:23]}', observation_id=f'obs-{digest[7:23]}', language='id',
                          text=text, sha256=digest) for digest, text in queue]
    batch = (router or EvidenceRouter(TaskRouteConfig.default())).drain(texts)
    return {'texts': len(texts)} | load_evidence_runs(
        conn, batch.evidence_runs, batch.extracted_claims, batch.extracted_summaries)


def refresh(conn: Any, *, sources: Sequence[str] = (), cities: Sequence[str] = CITIES[:1], dsn: str | None = None, max_pages: int = 1,
            max_listings: int = 30, say: Any = print) -> None:
    for source_id in sources:
        for city in cities_of(source_id, cities):
            say(collect(conn, source_id, city=city, max_pages=max_pages, max_listings=max_listings))
    say(dbt(STAGING, dsn=dsn))
    say(enrich(conn))
    say(dbt(MARTS, dsn=dsn))
