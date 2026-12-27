{{ config(materialized='table') }}

WITH active_staged_rooms AS (
    SELECT r.*
    FROM {{ ref('stg_mamikos__rooms') }} AS r
    INNER JOIN {{ source('raw', 'mamikos_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE

    UNION ALL

    SELECT r.*
    FROM {{ ref('stg_rukita__rooms') }} AS r
    INNER JOIN {{ source('raw', 'rukita_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE

    UNION ALL

    SELECT r.*
    FROM {{ ref('stg_cove__rooms') }} AS r
    INNER JOIN {{ source('raw', 'cove_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE

    UNION ALL

    SELECT r.*
    FROM {{ ref('stg_pinhome__rooms') }} AS r
    INNER JOIN {{ source('raw', 'pinhome_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE

    UNION ALL

    SELECT r.*
    FROM {{ ref('stg_infokost__rooms') }} AS r
    INNER JOIN {{ source('raw', 'infokost_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE

    UNION ALL

    SELECT r.*
    FROM {{ ref('stg_sewakost__rooms') }} AS r
    INNER JOIN {{ source('raw', 'sewakost_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE
),

fresh_rooms AS (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY source_id, source_room_key
            ORDER BY observed_at DESC, capture_id DESC
        ) AS rn
    FROM active_staged_rooms
    WHERE observed_at >= NOW() - INTERVAL '{{ var("active_freshness_days", 30) }} days'
)

SELECT
    source_id,
    source_room_key,
    source_building_key,
    capture_id,
    canonical_url,
    observed_at,
    building_title,
    room_variant_label,
    gender_policy,
    advertised_area_raw,
    raw_lat_token,
    raw_lon_token,
    parsed_lat,
    parsed_lon,
    price_box_raw,
    price_idr,
    promo_price_idr,
    billing_period,
    price_period_stated,
    is_from_price,
    structured_min_months,
    structured_availability,
    redacted_text,
    text_sha256
FROM fresh_rooms
WHERE rn = 1
