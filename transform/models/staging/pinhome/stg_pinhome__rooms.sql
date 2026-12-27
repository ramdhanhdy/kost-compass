{{ config(materialized='view') }}

WITH source_captures AS (
    SELECT
        capture_id,
        source_url,
        canonical_url,
        fetched_at,
        extracted_json -> 'page_meta' AS page_meta,
        CASE
            WHEN jsonb_typeof(extracted_json -> 'json_ld') = 'array'
             AND jsonb_array_length(extracted_json -> 'json_ld') > 0
            THEN extracted_json -> 'json_ld' -> 0
            ELSE '{}'::jsonb
        END AS ld,
        extracted_json -> 'dom_blocks' AS dom_blocks
    FROM {{ source('raw', 'pinhome_captures') }}
),

normalized AS (
    SELECT
        'pinhome'::text AS source_id,
        COALESCE(
            NULLIF(BTRIM(page_meta ->> 'legacy_id'), ''),
            NULLIF(BTRIM(ld ->> '@id'), ''),
            NULLIF(BTRIM(COALESCE(canonical_url, source_url)), '')
        )::text AS source_room_key,
        COALESCE(
            NULLIF(BTRIM(page_meta ->> 'legacy_id'), ''),
            NULLIF(BTRIM(ld ->> '@id'), ''),
            NULLIF(BTRIM(COALESCE(canonical_url, source_url)), '')
        )::text AS source_building_key,
        capture_id::text AS capture_id,
        COALESCE(
            NULLIF(BTRIM(page_meta ->> 'canonical_url'), ''),
            NULLIF(BTRIM(canonical_url), ''),
            source_url
        )::text AS canonical_url,
        fetched_at::timestamptz AS observed_at,
        NULLIF(BTRIM(COALESCE(
            ld ->> 'name',
            page_meta ->> 'title',
            ''
        )), '')::text AS building_title,
        NULLIF(BTRIM(dom_blocks ->> 'room_variant_label'), '')::text AS room_variant_label,
        {{ normalize_gender_policy("COALESCE(page_meta ->> 'gender', dom_blocks ->> 'gender_raw', ld ->> 'name', dom_blocks ->> 'description_raw')") }} AS gender_policy,
        NULLIF(BTRIM(COALESCE(
            ld -> 'address' ->> 'addressLocality',
            page_meta ->> 'area'
        )), '')::text AS advertised_area_raw,
        NULLIF(BTRIM(COALESCE(
            dom_blocks -> 'map_pin_raw' ->> 'lat_token',
            ld -> 'geo' ->> 'latitude'
        )), '')::text AS raw_lat_token,
        NULLIF(BTRIM(COALESCE(
            dom_blocks -> 'map_pin_raw' ->> 'lon_token',
            ld -> 'geo' ->> 'longitude'
        )), '')::text AS raw_lon_token,
        NULLIF(BTRIM(COALESCE(
            dom_blocks ->> 'price_box_raw',
            ld -> 'offers' ->> 'price'
        )), '')::text AS price_box_raw,
        COALESCE(
            CASE
                WHEN NULLIF(BTRIM(COALESCE(dom_blocks ->> 'price_idr', ld -> 'offers' ->> 'price')), '') ~ '^[0-9]+$'
                 AND (COALESCE(dom_blocks ->> 'price_idr', ld -> 'offers' ->> 'price'))::bigint >= {{ var('min_valid_rent_idr', 100000) }}
                THEN (COALESCE(dom_blocks ->> 'price_idr', ld -> 'offers' ->> 'price'))::bigint
                ELSE NULL::bigint
            END,
            {{ parse_idr_amount("dom_blocks ->> 'price_box_raw'") }}
        )::bigint AS price_idr,
        COALESCE(
            CASE
                WHEN NULLIF(BTRIM(dom_blocks ->> 'promo_idr'), '') ~ '^[0-9]+$'
                 AND (dom_blocks ->> 'promo_idr')::bigint >= {{ var('min_valid_rent_idr', 100000) }}
                THEN (dom_blocks ->> 'promo_idr')::bigint
                ELSE NULL::bigint
            END,
            {{ parse_idr_amount("dom_blocks ->> 'promo_box_raw'") }}
        )::bigint AS promo_price_idr,
        CASE
            WHEN LOWER(COALESCE(dom_blocks ->> 'price_period', '')) IN ('month', 'year', 'day')
                THEN LOWER(dom_blocks ->> 'price_period')::text
            WHEN LOWER(COALESCE(dom_blocks ->> 'price_box_raw', '')) ~ '(tahun|thn|tahunan|year)' THEN 'year'::text
            WHEN LOWER(COALESCE(dom_blocks ->> 'price_box_raw', '')) ~ '(hari|harian|malam|day)' THEN 'day'::text
            WHEN LOWER(COALESCE(dom_blocks ->> 'price_box_raw', '')) ~ '(bulan|bln|bulanan|month)' THEN 'month'::text
            ELSE 'unknown'::text
        END::text AS billing_period,
        COALESCE(
            CASE
                WHEN dom_blocks ? 'price_period_stated' AND dom_blocks ->> 'price_period_stated' IN ('true', 'false')
                THEN (dom_blocks ->> 'price_period_stated')::boolean
                ELSE NULL
            END,
            LOWER(COALESCE(dom_blocks ->> 'price_box_raw', '')) ~ '(bulan|bln|bulanan|month|tahun|thn|tahunan|year|hari|harian|malam|day)'
        )::boolean AS price_period_stated,
        COALESCE(
            CASE
                WHEN dom_blocks ? 'from_price' AND dom_blocks ->> 'from_price' IN ('true', 'false')
                THEN (dom_blocks ->> 'from_price')::boolean
                ELSE NULL
            END,
            LOWER(COALESCE(dom_blocks ->> 'price_box_raw', '')) ~ '(mulai\s+dari|start(?:ing)?\s+from)'
        )::boolean AS is_from_price,
        CASE
            WHEN NULLIF(BTRIM(dom_blocks ->> 'minimum_months'), '') ~ '^[0-9]{1,2}$'
            THEN (dom_blocks ->> 'minimum_months')::integer
            ELSE NULL::integer
        END AS structured_min_months,
        {{ normalize_availability("COALESCE(dom_blocks ->> 'availability_raw', ld -> 'offers' ->> 'availability')") }} AS structured_availability,
        BTRIM(CONCAT_WS(
            E'\n',
            NULLIF(BTRIM(COALESCE(ld ->> 'name', page_meta ->> 'title')), ''),
            NULLIF(BTRIM(COALESCE(dom_blocks ->> 'description_raw', ld ->> 'description')), '')
        ))::text AS redacted_text
    FROM source_captures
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
