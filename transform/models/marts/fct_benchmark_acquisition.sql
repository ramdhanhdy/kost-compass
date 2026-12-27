{{ config(materialized='table') }}

WITH all_captures AS (
    SELECT 'mamikos'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'mamikos_captures') }}

    UNION ALL

    SELECT 'rukita'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'rukita_captures') }}

    UNION ALL

    SELECT 'cove'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'cove_captures') }}

    UNION ALL

    SELECT 'pinhome'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'pinhome_captures') }}

    UNION ALL

    SELECT 'infokost'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'infokost_captures') }}

    UNION ALL

    SELECT 'sewakost'::text AS source_id, capture_id, acquisition_provider, acquisition_version, payload_format,
           is_shadow_benchmark, http_status, fetched_at, fetch_elapsed_ms, acquisition_cost_usd,
           has_structured_price_box, has_coordinate_tokens
    FROM {{ source('raw', 'sewakost_captures') }}
),

all_staged_rooms AS (
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_mamikos__rooms') }}
    UNION ALL
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_rukita__rooms') }}
    UNION ALL
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_cove__rooms') }}
    UNION ALL
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_pinhome__rooms') }}
    UNION ALL
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_infokost__rooms') }}
    UNION ALL
    SELECT source_id, capture_id, source_room_key, price_idr, billing_period, parsed_lat, parsed_lon
    FROM {{ ref('stg_sewakost__rooms') }}
),

capture_room_stats AS (
    SELECT
        r.source_id,
        r.capture_id,
        COUNT(DISTINCT CASE
            WHEN r.price_idr >= {{ var('min_valid_rent_idr', 100000) }}
             AND r.billing_period IN ('month', 'year')
            THEN r.source_room_key
        END) AS valid_room_count,
        BOOL_OR(
            loc.location_confidence IN ('verified_point', 'border_buffer', 'street_point')
            OR (r.parsed_lat IS NOT NULL AND r.parsed_lon IS NOT NULL)
        ) AS has_verified_point
    FROM all_staged_rooms AS r
    LEFT JOIN {{ ref('int_locations__validated') }} AS loc
        ON loc.source_id = r.source_id
       AND loc.capture_id = r.capture_id
       AND loc.source_room_key = r.source_room_key
    GROUP BY r.source_id, r.capture_id
)

SELECT
    c.source_id,
    c.acquisition_provider,
    c.acquisition_version,
    c.payload_format,
    c.is_shadow_benchmark,
    DATE_TRUNC('day', c.fetched_at)::date AS capture_date,
    COUNT(*) AS total_captures,
    COALESCE(SUM(crs.valid_room_count), 0)::bigint AS unique_valid_rooms,
    ROUND(AVG(CASE WHEN c.has_structured_price_box THEN 1.0 ELSE 0.0 END)::numeric, 4) AS pct_structured_price_box,
    ROUND(AVG(CASE WHEN c.has_coordinate_tokens THEN 1.0 ELSE 0.0 END)::numeric, 4) AS pct_coordinate_tokens,
    ROUND(AVG(CASE WHEN COALESCE(crs.has_verified_point, FALSE) THEN 1.0 ELSE 0.0 END)::numeric, 4) AS pct_verified_point,
    ROUND(AVG(CASE WHEN c.http_status >= 400 OR c.http_status = 0 THEN 1.0 ELSE 0.0 END)::numeric, 4) AS failure_rate,
    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY c.fetch_elapsed_ms) AS p50_fetch_ms,
    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY c.fetch_elapsed_ms) AS p95_fetch_ms,
    COALESCE(SUM(c.acquisition_cost_usd), 0)::numeric(12,6) AS total_cost_usd,
    CASE
        WHEN COALESCE(SUM(crs.valid_room_count), 0) > 0
        THEN ROUND((COALESCE(SUM(c.acquisition_cost_usd), 0) * 1000.0 / SUM(crs.valid_room_count))::numeric, 4)
        ELSE NULL::numeric
    END AS usd_per_1000_valid_rooms
FROM all_captures AS c
LEFT JOIN capture_room_stats AS crs
    ON crs.source_id = c.source_id
   AND crs.capture_id = c.capture_id
GROUP BY
    c.source_id,
    c.acquisition_provider,
    c.acquisition_version,
    c.payload_format,
    c.is_shadow_benchmark,
    DATE_TRUNC('day', c.fetched_at)::date
