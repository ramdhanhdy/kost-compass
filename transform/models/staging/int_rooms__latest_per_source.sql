{{ config(materialized='table') }}

WITH active_staged_rooms AS (
    {%- for source_id in ['mamikos', 'rukita', 'cove', 'pinhome', 'infokost', 'sewakost'] %}
    {% if not loop.first %}UNION ALL{% endif %}
    SELECT r.*
    FROM {{ ref('stg_' ~ source_id ~ '__rooms') }} AS r
    INNER JOIN {{ source('raw', source_id ~ '_captures') }} AS c
        ON c.capture_id = r.capture_id
    WHERE c.is_shadow_benchmark = FALSE
    {%- endfor %}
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
    advertised_subarea_raw,
    photo_url,
    house_number,
    streets,
    ad_changed_on,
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
    ticked_private_bathroom,
    redacted_text,
    text_sha256,
    building_details,
    room_details
FROM fresh_rooms
WHERE rn = 1
