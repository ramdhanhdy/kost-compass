{# Raw site tokens to the uniform room contract. Every unpacker writes the same shape, so all sources share this. #}
{% macro stage_rooms(source_id) -%}
WITH rooms AS (
    SELECT
        c.capture_id,
        c.canonical_url,
        c.fetched_at,
        c.extracted_json -> 'building' AS b,
        r.room,
        {{ parse_idr_amount("r.room ->> 'price_raw'") }} AS price_idr,
        LOWER(COALESCE(r.room ->> 'period_raw', '')) AS period
    FROM {{ source('raw', source_id ~ '_captures') }} AS c
    CROSS JOIN LATERAL jsonb_array_elements(c.extracted_json -> 'rooms') AS r(room)
    WHERE c.artifact_role = 'detail_page'
)

SELECT
    '{{ source_id }}'::text AS source_id,
    (room ->> 'key')::text AS source_room_key,
    (b ->> 'key')::text AS source_building_key,
    capture_id::text AS capture_id,
    COALESCE(room ->> 'url', canonical_url)::text AS canonical_url,
    fetched_at::timestamptz AS observed_at,
    (b ->> 'title')::text AS building_title,
    (room ->> 'label')::text AS room_variant_label,
    COALESCE(
        {{ normalize_gender_policy("room ->> 'gender_raw'") }},
        {{ normalize_gender_policy("b ->> 'gender_raw'") }}
    )::text AS gender_policy,
    (b ->> 'area_raw')::text AS advertised_area_raw,
    (b ->> 'subarea_raw')::text AS advertised_subarea_raw,
    (b ->> 'photo_url')::text AS photo_url,
    (b ->> 'house_number')::text AS house_number,
    (b -> 'streets')::jsonb AS streets,
    (b ->> 'changed_on')::date AS ad_changed_on,
    (b ->> 'lat_token')::text AS raw_lat_token,
    (b ->> 'lon_token')::text AS raw_lon_token,
    {{ parse_lat_in_indonesia("b ->> 'lat_token'") }} AS parsed_lat,
    {{ parse_lon_in_indonesia("b ->> 'lon_token'") }} AS parsed_lon,
    (room ->> 'price_raw')::text AS price_box_raw,
    price_idr::bigint AS price_idr,
    ({{ parse_idr_amount("room ->> 'promo_raw'") }})::bigint AS promo_price_idr,
    CASE
        WHEN period ~ '(tahun|year)' THEN 'year'
        WHEN period ~ '(minggu|week)' THEN 'week'
        WHEN period ~ '(hari|day|dai|night)' THEN 'day'
        WHEN period ~ '(bulan|month)' OR price_idr IS NOT NULL THEN 'month'
        ELSE 'unknown'
    END::text AS billing_period,
    (period <> '')::boolean AS price_period_stated,
    (LOWER(COALESCE(room ->> 'price_raw', '')) ~ '\m(mulai|start)')::boolean AS is_from_price,
    CASE WHEN room ->> 'min_months_raw' ~ '^[0-9]{1,2}$' THEN (room ->> 'min_months_raw')::integer END AS structured_min_months,
    -- A room called free in an ad nobody touched for months is a question, not a fact. Full stays full.
    CASE WHEN (b ->> 'changed_on')::date < fetched_at::date - {{ var('vacancy_trust_days', 90) }}
         THEN REPLACE({{ normalize_availability("room ->> 'availability_raw'") }}, 'available', 'unknown')
         ELSE {{ normalize_availability("room ->> 'availability_raw'") }} END AS structured_availability,
    (room ->> 'bath_raw' = 'yes')::boolean AS ticked_private_bathroom,
    COALESCE(room ->> 'text', '')::text AS redacted_text,
    {{ compute_text_sha256("room ->> 'text'") }} AS text_sha256,
    (b -> 'details')::jsonb AS building_details,
    (room -> 'details')::jsonb AS room_details
FROM rooms
{%- endmacro %}
