-- WAP Circuit Breaker 1: Source Retention Threshold
-- Fails if any enabled source drops below 50% of its previous published room count
-- (when previous_published_rooms >= 15), protecting against broken site selectors.

WITH latest_snapshot_ts AS (
    SELECT MAX(dbt_valid_from) AS max_valid_from
    FROM {{ ref('snp_source_rooms') }}
),

previous_published AS (
    SELECT
        s.source_id,
        COUNT(DISTINCT s.source_room_key) AS previous_published_rooms
    FROM {{ ref('snp_source_rooms') }} AS s
    CROSS JOIN latest_snapshot_ts AS l
    WHERE l.max_valid_from IS NOT NULL
      AND s.dbt_valid_from < l.max_valid_from
      AND (s.dbt_valid_to IS NULL OR s.dbt_valid_to >= l.max_valid_from)
      AND s.price_idr >= {{ var('min_valid_rent_idr', 100000) }}
      AND s.billing_period IN ('month', 'year')
    GROUP BY s.source_id
),

current_valid AS (
    SELECT
        source_id,
        COUNT(*) AS current_valid_rooms
    FROM {{ ref('fct_active_offers') }}
    GROUP BY source_id
)

SELECT
    p.source_id,
    p.previous_published_rooms,
    COALESCE(c.current_valid_rooms, 0) AS current_valid_rooms,
    ROUND(
        (COALESCE(c.current_valid_rooms, 0)::numeric / p.previous_published_rooms::numeric),
        4
    ) AS retention_ratio
FROM previous_published AS p
LEFT JOIN current_valid AS c
    ON c.source_id = p.source_id
WHERE p.previous_published_rooms >= {{ var('source_retention_min_previous', 15) }}
  AND COALESCE(c.current_valid_rooms, 0) < ({{ var('source_retention_ratio', 0.50) }} * p.previous_published_rooms)
