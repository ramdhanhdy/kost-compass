-- WAP Circuit Breaker 3: Quarantine Rate Within Cap
-- Halts publication if systemic parser regressions quarantine more than 15% of staged rooms.
-- An old ad says nothing about the parser, so it does not count.

WITH counts AS (
    SELECT
        (SELECT COUNT(*) FROM {{ ref('fct_quarantined_listings') }} WHERE quarantine_reason_code <> 'outdated_ad') AS quarantined_count,
        (SELECT COUNT(*) FROM {{ ref('int_rooms__latest_per_source') }}) AS total_staged_count
)

SELECT
    quarantined_count,
    total_staged_count,
    ROUND(
        (quarantined_count::numeric / NULLIF(total_staged_count, 0)::numeric),
        4
    ) AS quarantine_rate
FROM counts
WHERE total_staged_count > 0
  AND (quarantined_count::double precision / total_staged_count::double precision) > {{ var('quarantine_rate_cap', 0.15) }}
