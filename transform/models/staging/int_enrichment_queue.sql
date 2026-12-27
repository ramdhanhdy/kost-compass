{{ config(materialized='view') }}

WITH distinct_texts AS (
    SELECT
        text_sha256,
        MIN(redacted_text) AS redacted_text,
        MIN(source_id) AS sample_source_id,
        MIN(source_room_key) AS sample_source_room_key,
        COUNT(*) AS room_count,
        MAX(observed_at) AS latest_observed_at
    FROM {{ ref('int_rooms__latest_per_source') }}
    WHERE NULLIF(BTRIM(redacted_text), '') IS NOT NULL
    GROUP BY text_sha256
),

active_text_providers AS (
    SELECT DISTINCT
        task,
        active_provider AS provider,
        active_version AS provider_version
    FROM {{ ref('active_provider_routing') }}
    WHERE task = 'extract'
      AND tier = 'tier_1'  -- tier 2 only fills gaps, so it owes no result per text
),

required_pairs AS (
    SELECT
        t.text_sha256,
        t.redacted_text,
        t.sample_source_id,
        t.sample_source_room_key,
        t.room_count,
        t.latest_observed_at,
        p.task,
        p.provider,
        p.provider_version
    FROM distinct_texts AS t
    CROSS JOIN active_text_providers AS p
),

uncached AS (
    SELECT
        rp.text_sha256,
        rp.redacted_text,
        rp.sample_source_id,
        rp.sample_source_room_key,
        rp.room_count,
        rp.latest_observed_at,
        rp.task,
        rp.provider,
        rp.provider_version
    FROM required_pairs AS rp
    LEFT JOIN {{ source('raw', 'evidence_runs') }} AS er
        ON er.input_digest = rp.text_sha256
       AND er.task = rp.task
       AND er.provider = rp.provider
       AND er.provider_version = rp.provider_version
       AND er.status IN ('succeeded', 'invalid')
    WHERE er.replay_key IS NULL
)

SELECT
    text_sha256,
    redacted_text,
    sample_source_id,
    sample_source_room_key,
    room_count,
    latest_observed_at,
    ARRAY_AGG(DISTINCT task ORDER BY task) AS pending_tasks,
    ARRAY_AGG(DISTINCT (provider || ':' || provider_version) ORDER BY (provider || ':' || provider_version)) AS pending_providers
FROM uncached
GROUP BY
    text_sha256,
    redacted_text,
    sample_source_id,
    sample_source_room_key,
    room_count,
    latest_observed_at
