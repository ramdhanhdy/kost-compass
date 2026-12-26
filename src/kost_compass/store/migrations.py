"""Numbered schema migrations. Append a new entry; never edit a released one.

Each entry is ``(number, statements)``. One migration runs in one transaction,
together with the ``user_version`` that records it.
"""

from __future__ import annotations

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, (
        '''CREATE TABLE policies (
            seq INTEGER PRIMARY KEY,
            source_id TEXT NOT NULL,
            body TEXT NOT NULL)''',
        'CREATE INDEX policies_source ON policies (source_id, seq)',
        '''CREATE TABLE observations (
            observation_id TEXT PRIMARY KEY,
            body TEXT NOT NULL)''',
        # Append-only. An offer is the set of its sightings; its current bundle is
        # the newest sighting of the highest version.
        '''CREATE TABLE sightings (
            seq INTEGER PRIMARY KEY,
            offer_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            source_id TEXT NOT NULL,
            offer_key TEXT NOT NULL,
            data_kind TEXT NOT NULL,
            observation_id TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            terms TEXT NOT NULL,
            bundle TEXT NOT NULL)''',
        'CREATE INDEX sightings_offer ON sightings (offer_id, version, observed_at, seq)',
        'CREATE INDEX sightings_key ON sightings (source_id, offer_key)',
        '''CREATE TABLE scenarios (
            scenario_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            body TEXT NOT NULL,
            PRIMARY KEY (scenario_id, version))''',
        '''CREATE TABLE overrides (
            seq INTEGER PRIMARY KEY,
            scenario_id TEXT NOT NULL,
            assumption_id TEXT NOT NULL,
            offer_id TEXT,
            field TEXT NOT NULL,
            key TEXT,
            body TEXT NOT NULL,
            ended_at TEXT,
            ended_by TEXT)''',
        'CREATE INDEX overrides_scenario ON overrides (scenario_id, seq)',
        '''CREATE TABLE reviews (
            seq INTEGER PRIMARY KEY,
            decision_id TEXT NOT NULL UNIQUE,
            claim_id TEXT NOT NULL,
            body TEXT NOT NULL)''',
        'CREATE INDEX reviews_claim ON reviews (claim_id, seq)',
        '''CREATE TABLE edges (
            seq INTEGER PRIMARY KEY,
            edge_id TEXT NOT NULL UNIQUE,
            left_observation_id TEXT NOT NULL,
            right_observation_id TEXT NOT NULL,
            supersedes TEXT,
            body TEXT NOT NULL)''',
        '''CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            body TEXT NOT NULL)''',
        '''CREATE TABLE work (
            seq INTEGER PRIMARY KEY,
            run_id TEXT NOT NULL,
            key TEXT NOT NULL,
            state TEXT NOT NULL,
            attempts INTEGER NOT NULL,
            lease_expires_at TEXT,
            error_category TEXT,
            UNIQUE (run_id, key))''',
        '''CREATE TABLE replays (
            replay_key TEXT PRIMARY KEY,
            body TEXT NOT NULL)''',
    )),
)
