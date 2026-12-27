{{ config(materialized='table') }}

WITH rooms AS (
    SELECT *
    FROM {{ ref('int_rooms__latest_per_source') }}
),

claims AS (
    SELECT *
    FROM {{ ref('int_claims__reconciled') }}
),

locations AS (
    SELECT
        source_id,
        source_room_key,
        location_confidence,
        kecamatan_name
    FROM {{ ref('int_locations__validated') }}
),

evaluated AS (
    SELECT
        r.source_id || ':' || r.source_room_key AS offer_id,
        r.source_id,
        r.source_room_key,
        r.capture_id,
        r.canonical_url,
        r.observed_at,
        r.building_title,
        r.price_box_raw,
        r.price_idr,
        r.billing_period,
        loc.location_confidence,
        loc.kecamatan_name,
        clm.has_prompt_injection,
        CASE
            WHEN clm.has_prompt_injection = TRUE THEN 'prompt_injection_flagged'
            WHEN r.billing_period IN ('day', 'week') THEN 'short_stay_rate_only'
            WHEN r.price_idr IS NULL OR r.price_idr < {{ var('min_valid_rent_idr', 100000) }} THEN 'missing_or_below_floor_price'
            WHEN r.billing_period = 'month' AND clm.has_private_bathroom = FALSE AND r.price_idr >= {{ var('max_shared_bathroom_rent_idr') }} THEN 'implausible_price'
            WHEN r.ad_changed_on < r.observed_at::date - {{ var('outdated_ad_days', 730) }} THEN 'outdated_ad'
            WHEN r.billing_period NOT IN ('month', 'year') OR NULLIF(BTRIM(r.canonical_url), '') IS NULL THEN 'contract_validation_error'
            ELSE NULL
        END AS quarantine_reason_code
    FROM rooms AS r
    INNER JOIN claims AS clm
        ON clm.source_id = r.source_id
       AND clm.source_room_key = r.source_room_key
    LEFT JOIN locations AS loc
        ON loc.source_id = r.source_id
       AND loc.source_room_key = r.source_room_key
)

SELECT
    offer_id,
    source_id,
    source_room_key,
    capture_id,
    canonical_url,
    observed_at,
    building_title,
    price_box_raw,
    price_idr,
    billing_period,
    location_confidence,
    kecamatan_name,
    quarantine_reason_code
FROM evaluated
WHERE quarantine_reason_code IS NOT NULL
