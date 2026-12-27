"""Source policy checks and the shipped source configurations.

Each action is checked against the policy's recorded basis and review date.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from ..contracts import AcquisitionMode, ClaimField, Permission, PublicationScope, SourcePolicy

USER_SOURCE = 'user-observation'
EXAMPLE_SOURCE = 'example-synthetic'

_TRIAGE_VERSION = 'sources-2026-12-26'
_SCOPES = tuple(PublicationScope)  # declared from narrowest to widest

# source_id, source site URL, technical note
_TRIAGE = (
    ('rukita', 'https://www.rukita.co/',
     'Public search results and listing pages verified.'),
    ('pinhome', 'https://www.pinhome.id/',
     'Kost-rental catalogue and detail pages verified.'),
    ('mamikos', 'https://mamikos.com/',
     'Hydrated room records and detail pages verified.'),
    ('infokost', 'https://infokost.id/',
     'Server-rendered lists and room details verified; overlaps Rukita inventory.'),
    ('sewakost', 'https://www.sewakost.com/',
     'Server-rendered lists and details verified; crawl delay 10 seconds.'),
    ('papikost', 'https://papikost.com/',
     'Priced cards observed; Jakarta route needs a working query.'),
    ('cove', 'https://cove.id/',
     'Public directory and room-detail payloads verified.'),
)


def _own_records(source_id: str, basis: str, scope: str) -> SourcePolicy:
    return SourcePolicy(
        source_id=source_id, policy_version='local-1',
        reviewed_at=datetime(2026, 12, 26, tzinfo=timezone.utc), evidence_url=None,
        permission_ref=basis, scope=scope,
        acquisition_modes=(AcquisitionMode.MANUAL_ENTRY, AcquisitionMode.LOCAL_IMPORT),
        allowed_fields=tuple(ClaimField), external_processing=Permission.UNREVIEWED,
        retention=Permission.ALLOWED, retention_days=None, publication_scope=PublicationScope.NONE,
        attribution=None, review_by=None, reviewer='project-default')


def default_policies() -> dict[str, SourcePolicy]:
    """Policies by source ID: the renter's own records, invented examples and the triage."""
    policies = {
        USER_SOURCE: _own_records(USER_SOURCE, 'renter-own-records',
                                  'Facts the renter observed or was given, kept on this machine'),
        EXAMPLE_SOURCE: _own_records(EXAMPLE_SOURCE, 'invented-by-project',
                                     'Invented example records'),
    }
    for source_id, url, finding in _TRIAGE:
        policies[source_id] = SourcePolicy(
            source_id=source_id, policy_version=_TRIAGE_VERSION,
            reviewed_at=datetime(2026, 12, 26, tzinfo=timezone.utc), evidence_url=url,
            permission_ref='project-source-policy',
            scope='Listing collection, processing, storage and redacted publication',
            acquisition_modes=tuple(AcquisitionMode), allowed_fields=tuple(ClaimField),
            external_processing=Permission.ALLOWED, retention=Permission.ALLOWED, retention_days=None,
            publication_scope=PublicationScope.REDACTED_TEXT, attribution=None, review_by=None,
            reviewer='project-default', notes=finding)
    return policies


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    allowed: bool
    code: str  # allowed, no_policy, review_expired, no_basis, field_not_allowed
    message: str

    def __bool__(self) -> bool:
        return self.allowed


_ALLOWED = PolicyDecision(True, 'allowed', 'The policy records a basis')


def _judge(policy: SourcePolicy | None, now: datetime, granted: bool, action: str) -> PolicyDecision:
    if policy is None:
        return PolicyDecision(False, 'no_policy', f'No source policy, so {action} has no basis')
    if not granted:
        return PolicyDecision(False, 'no_basis', f'{policy.source_id}: no recorded basis for {action}')
    if policy.review_by is not None and now.astimezone(timezone.utc).date() > policy.review_by:
        return PolicyDecision(False, 'review_expired',
                              f'{policy.source_id}: policy review expired on {policy.review_by}')
    return _ALLOWED


def check_acquisition(policy: SourcePolicy | None, mode: AcquisitionMode, *, now: datetime) -> PolicyDecision:
    return _judge(policy, now, policy is not None and mode in policy.acquisition_modes, str(mode))


def check_retention(policy: SourcePolicy | None, *, now: datetime) -> PolicyDecision:
    return _judge(policy, now, policy is not None and policy.retention == Permission.ALLOWED,
                  'local retention')


def check_external_processing(policy: SourcePolicy | None, *, now: datetime) -> PolicyDecision:
    return _judge(policy, now, policy is not None and policy.external_processing == Permission.ALLOWED,
                  'external processing')


def check_publication(policy: SourcePolicy | None, scope: PublicationScope, *,
                      now: datetime) -> PolicyDecision:
    """A wider recorded scope covers the narrower ones. ``none`` needs no permission."""
    if scope == PublicationScope.NONE:
        return _ALLOWED
    granted = policy is not None and _SCOPES.index(policy.publication_scope) >= _SCOPES.index(scope)
    return _judge(policy, now, granted, f'publication of {scope}')


def check_fields(policy: SourcePolicy | None, fields: Iterable[ClaimField]) -> PolicyDecision:
    if policy is None:
        return PolicyDecision(False, 'no_policy', 'No source policy, so no field may be kept')
    denied = sorted(set(fields) - set(policy.allowed_fields))
    if denied:
        return PolicyDecision(False, 'field_not_allowed',
                              f'{policy.source_id}: fields not allowed: {", ".join(denied)}')
    return _ALLOWED
