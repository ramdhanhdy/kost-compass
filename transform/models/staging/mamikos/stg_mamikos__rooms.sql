{{ config(materialized='view') }}

WITH source_captures AS (
    SELECT
        capture_id,
        source_url,
        canonical_url,
        fetched_at,
        extracted_json
    FROM {{ source('raw', 'mamikos_captures') }}
),

expanded AS (
    SELECT
        c.capture_id,
        c.source_url,
        c.canonical_url,
        c.fetched_at,
        c.extracted_json,
        c.extracted_json -> 'page_meta' AS page_meta,
        c.extracted_json -> 'hydration' AS hydration,
        c.extracted_json -> 'dom_blocks' AS dom_blocks,
        room_elem.room_json,
        room_elem.room_idx
    FROM source_captures AS c
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE
            WHEN jsonb_typeof(c.extracted_json -> 'hydration' -> 'rooms') = 'array'
             AND jsonb_array_length(c.extracted_json -> 'hydration' -> 'rooms') > 0
            THEN c.extracted_json -> 'hydration' -> 'rooms'
            ELSE jsonb_build_array(jsonb_build_object())
        END
    ) WITH ORDINALITY AS room_elem(room_json, room_idx)
),

normalized AS (
    SELECT
        'mamikos'::text AS source_id,
        COALESCE(
            NULLIF(BTRIM(room_json ->> 'room_id'), ''),
            NULLIF(BTRIM(room_json ->> 'slug'), ''),
            NULLIF(BTRIM(hydration ->> '_id'), ''),
            NULLIF(BTRIM(page_meta ->> 'legacy_id'), ''),
            NULLIF(BTRIM(COALESCE(canonical_url, source_url)), '')
                || CASE WHEN room_idx > 1 THEN '#room-' || room_idx::text ELSE '' END
        )::text AS source_room_key,
        COALESCE(
            NULLIF(BTRIM(hydration ->> 'building_id'), ''),
            NULLIF(BTRIM(hydration ->> 'slug'), ''),
            NULLIF(BTRIM(room_json ->> 'room_id'), ''),
            NULLIF(BTRIM(page_meta ->> 'legacy_id'), ''),
            NULLIF(BTRIM(COALESCE(canonical_url, source_url)), '')
        )::text AS source_building_key,
        capture_id::text AS capture_id,
        COALESCE(
            NULLIF(BTRIM(room_json ->> 'canonical_url'), ''),
            NULLIF(BTRIM(page_meta ->> 'canonical_url'), ''),
            NULLIF(BTRIM(canonical_url), ''),
            source_url
        )::text AS canonical_url,
        fetched_at::timestamptz AS observed_at,
        NULLIF(BTRIM(COALESCE(
            hydration ->> 'room_title',
            hydration ->> 'building_title',
            page_meta ->> 'title',
            ''
        )), '')::text AS building_title,
        NULLIF(BTRIM(COALESCE(
            room_json ->> 'variant_label',
            room_json ->> 'room_type_name',
            room_json ->> 'name'
        )), '')::text AS room_variant_label,
        {{ normalize_gender_policy("COALESCE(room_json ->> 'gender', hydration ->> 'gender', page_meta ->> 'gender')") }} AS gender_policy,
        NULLIF(BTRIM(COALESCE(
            hydration ->> 'area_subdistrict',
            hydration ->> 'area_label',
            page_meta ->> 'area'
        )), '')::text AS advertised_area_raw,
        NULLIF(BTRIM(COALESCE(
            room_json ->> 'latitude',
            hydration ->> 'latitude',
            dom_blocks -> 'map_pin_raw' ->> 'lat_token'
        )), '')::text AS raw_lat_token,
        NULLIF(BTRIM(COALESCE(
            room_json ->> 'longitude',
            hydration ->> 'longitude',
            dom_blocks -> 'map_pin_raw' ->> 'lon_token'
        )), '')::text AS raw_lon_token,
        NULLIF(BTRIM(COALESCE(
            room_json ->> 'price_box_raw',
            room_json ->> 'price_title_format',
            hydration ->> 'price_title_format',
            dom_blocks ->> 'price_box_raw'
        )), '')::text AS price_box_raw,
        COALESCE(
            CASE
                WHEN NULLIF(BTRIM(COALESCE(room_json ->> 'price_monthly', hydration ->> 'price_monthly', dom_blocks ->> 'price_idr')), '') ~ '^[0-9]+$'
                 AND (COALESCE(room_json ->> 'price_monthly', hydration ->> 'price_monthly', dom_blocks ->> 'price_idr'))::bigint >= {{ var('min_valid_rent_idr', 100000) }}
                THEN (COALESCE(room_json ->> 'price_monthly', hydration ->> 'price_monthly', dom_blocks ->> 'price_idr'))::bigint
                ELSE NULL::bigint
            END,
            {{ parse_idr_amount("COALESCE(room_json ->> 'price_box_raw', room_json ->> 'price_title_format', hydration ->> 'price_title_format', dom_blocks ->> 'price_box_raw')") }}
        )::bigint AS price_idr,
        COALESCE(
            CASE
                WHEN NULLIF(BTRIM(COALESCE(room_json ->> 'promo_price_idr', hydration ->> 'promo_price_idr', dom_blocks ->> 'promo_idr')), '') ~ '^[0-9]+$'
                 AND (COALESCE(room_json ->> 'promo_price_idr', hydration ->> 'promo_price_idr', dom_blocks ->> 'promo_idr'))::bigint >= {{ var('min_valid_rent_idr', 100000) }}
                THEN (COALESCE(room_json ->> 'promo_price_idr', hydration ->> 'promo_price_idr', dom_blocks ->> 'promo_idr'))::bigint
                ELSE NULL::bigint
            END,
            {{ parse_idr_amount("COALESCE(room_json ->> 'promo_box_raw', dom_blocks ->> 'promo_box_raw')") }}
        )::bigint AS promo_price_idr,
        CASE
            WHEN LOWER(COALESCE(room_json ->> 'billing_period', dom_blocks ->> 'price_period', '')) IN ('month', 'year', 'day')
                THEN LOWER(COALESCE(room_json ->> 'billing_period', dom_blocks ->> 'price_period'))::text
            WHEN LOWER(COALESCE(room_json ->> 'price_box_raw', dom_blocks ->> 'price_box_raw', '')) ~ '(tahun|thn|year)' THEN 'year'::text
            WHEN LOWER(COALESCE(room_json ->> 'price_box_raw', dom_blocks ->> 'price_box_raw', '')) ~ '(hari|malam|day)' THEN 'day'::text
            WHEN LOWER(COALESCE(room_json ->> 'price_box_raw', dom_blocks ->> 'price_box_raw', '')) ~ '(bulan|bln|month)' THEN 'month'::text
            WHEN NULLIF(BTRIM(COALESCE(room_json ->> 'price_monthly', hydration ->> 'price_monthly')), '') IS NOT NULL THEN 'month'::text
            ELSE 'unknown'::text
        END::text AS billing_period,
        COALESCE(
            CASE
                WHEN dom_blocks ? 'price_period_stated' AND dom_blocks ->> 'price_period_stated' IN ('true', 'false')
                THEN (dom_blocks ->> 'price_period_stated')::boolean
                ELSE NULL
            END,
            LOWER(COALESCE(room_json ->> 'price_box_raw', dom_blocks ->> 'price_box_raw', '')) ~ '(bulan|bln|month|tahun|thn|year|hari|malam|day)',
            NULLIF(BTRIM(COALESCE(room_json ->> 'price_monthly', hydration ->> 'price_monthly')), '') IS NOT NULL
        )::boolean AS price_period_stated,
        COALESCE(
            CASE
                WHEN dom_blocks ? 'from_price' AND dom_blocks ->> 'from_price' IN ('true', 'false')
                THEN (dom_blocks ->> 'from_price')::boolean
                ELSE NULL
            END,
            LOWER(COALESCE(room_json ->> 'price_box_raw', dom_blocks ->> 'price_box_raw', '')) ~ '(mulai\s+dari|start(?:ing)?\s+from)'
        )::boolean AS is_from_price,
        CASE
            WHEN NULLIF(BTRIM(COALESCE(room_json ->> 'min_months', hydration ->> 'min_month', dom_blocks ->> 'minimum_months')), '') ~ '^[0-9]{1,2}$'
            THEN (COALESCE(room_json ->> 'min_months', hydration ->> 'min_month', dom_blocks ->> 'minimum_months'))::integer
            ELSE NULL::integer
        END AS structured_min_months,
        {{ normalize_availability(
            "COALESCE(room_json ->> 'availability_label', hydration ->> 'availability_label', dom_blocks ->> 'availability_raw')",
            "COALESCE(room_json ->> 'available_room', hydration ->> 'available_room')"
        ) }} AS structured_availability,
        BTRIM(CONCAT_WS(
            E'\n',
            NULLIF(BTRIM(COALESCE(hydration ->> 'room_title', page_meta ->> 'title')), ''),
            NULLIF(BTRIM(COALESCE(room_json ->> 'variant_label', room_json ->> 'room_type_name')), ''),
            NULLIF(BTRIM(COALESCE(room_json ->> 'description_redacted', hydration ->> 'description', dom_blocks ->> 'description_raw')), '')
        ))::text AS redacted_text
    FROM expanded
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
    {{ parse_lat_in_indonesia('raw_lat_token') }} AS parsed_lat,
    {{ parse_lon_in_indonesia('raw_lon_token') }} AS parsed_lon,
    price_box_raw,
    price_idr,
    promo_price_idr,
    billing_period,
    price_period_stated,
    is_from_price,
    structured_min_months,
    structured_availability,
    redacted_text,
    {{ compute_text_sha256('redacted_text') }} AS text_sha256
FROM normalized
