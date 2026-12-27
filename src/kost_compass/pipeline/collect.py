"""Run a concrete source connector and store every fetched response as raw capture."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..ingest.connector import Bounds, Response, Transport, run_connector
from ..ingest.connectors import ADAPTER_VERSION, adapter_for
from ..ingest.connectors.http import RequestsTransport
from ..ingest.policy import default_policies
from .paths import DataPaths
from .raw import RawCapture, capture_bytes
from .runs import FAILED, SUCCEEDED, RunLedger, RunRecord, utc_now


@dataclass
class CapturingTransport:
    """Store each response body in the raw zone before returning it to the runner."""

    paths: DataPaths
    run_id: str
    inner: Transport
    source_id: str
    captures: list[RawCapture] = field(default_factory=list)
    adapter_version: str = ADAPTER_VERSION

    def get(self, url: str, *, max_bytes: int) -> Response:
        response = self.inner.get(url, max_bytes=max_bytes)
        content_type = response.headers.get('content-type', 'text/html; charset=utf-8')
        capture = capture_bytes(
            self.paths, response.body, source_id=self.source_id, run_id=self.run_id, url=url,
            status=response.status, headers=response.headers, content_type=content_type,
            adapter='source-html', adapter_version=self.adapter_version,
            metadata={'format': 'html'},
        )
        self.captures.append(capture)
        return response


def default_bounds() -> Bounds:
    return Bounds(regions=('jakarta-selatan',), max_pages=1, max_requests=25, max_bytes=4_000_000,
                  max_seconds=120.0, min_delay_seconds=10.0)


def collect_source(
    paths: DataPaths,
    ledger: RunLedger,
    *,
    source_id: str,
    bounds: Bounds | None = None,
    transport: Transport | None = None,
    cursor: str | None = None,
    policy: Any | None = None,
) -> RunRecord:
    """Fetch one source through its configured adapter; raw pages are kept for reparse."""
    paths.ensure()
    connector = adapter_for(source_id)
    chosen_bounds = bounds or default_bounds()
    run = ledger.start('collect', source_id, cursor=cursor)
    try:
        capturing = CapturingTransport(paths, run.run_id, transport or RequestsTransport(), source_id)
        chosen_policy = policy or default_policies().get(source_id)
        report = run_connector(
            connector, capturing, chosen_bounds, get_policy=lambda _: chosen_policy, now=utc_now(),
            cursor=cursor,
        )
        limit_stops = ('max_requests', 'max_bytes', 'max_seconds')
        succeeded = report.status in ('complete', 'bounded') or (
            report.status == 'stopped' and report.stop_reason in limit_stops)
        ledger.finish(
            run.run_id, SUCCEEDED if succeeded else FAILED,
            counts={**report.counts, 'captures': len(capturing.captures),
                    'source_status': report.status},
            cursor=report.cursor,
            artifact=paths.run_manifest(source_id, run.run_id).relative_to(paths.root).as_posix(),
            error=None if succeeded else (report.stop_reason or report.status),
        )
        ledger.save_checkpoint(source_id, 'collect', report.cursor)
        finished = ledger.get(run.run_id)
        if finished is None:
            raise RuntimeError(f'collect run disappeared: {run.run_id}')
        return finished
    except BaseException as error:
        ledger.finish(run.run_id, FAILED, error=f'{type(error).__name__}: {error}')
        raise
