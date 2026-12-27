{{ config(
    materialized='table',
    post_hook=[
        "CREATE INDEX IF NOT EXISTS idx_fct_active_offers_geom ON {{ this }} USING GIST (serving_geom)",
        "CREATE INDEX IF NOT EXISTS idx_fct_active_offers_gender_price ON {{ this }} (gender_policy, ordinary_rent_idr)"
    ]
) }}

WITH rooms AS (
    SELECT *
    FROM {{ ref('int_rooms__latest_per_source') }}
),

locations AS (
    SELECT *
    FROM {{ ref('int_locations__validated') }}
),

surroundings AS (
    SELECT *
    FROM {{ ref('int_property_surroundings') }}
),

claims AS (
    SELECT *
    FROM {{ ref('int_claims__reconciled') }}
),

resolved AS (
    SELECT *
    FROM {{ ref('int_properties__resolved') }}
),

active_summaries AS (
    SELECT DISTINCT ON (s.input_digest)
        s.input_digest,
        s.summary_text,
        s.claim_ids,
        s.from_template
    FROM {{ source('raw', 'extracted_summaries') }} AS s
    INNER JOIN {{ ref('active_provider_routing') }} AS rt
        ON rt.task = 'summarize'
       AND rt.active_provider = s.provider
       AND rt.active_version = s.provider_version
    WHERE s.summary_verified = TRUE
    ORDER BY s.input_digest, rt.tier ASC, s.extracted_at DESC
),

eligible_rows AS (
    SELECT
        r.source_id || ':' || r.source_room_key AS offer_id,
        r.source_id,
        r.source_room_key,
        r.source_building_key,
        r.capture_id,
        res.canonical_property_id,
        res.canonical_room_type_id,
        res.resolution_status,
        r.canonical_url,
        r.observed_at,
        r.building_title,
        r.room_variant_label,
        r.gender_policy,
        r.advertised_area_raw,
        r.photo_url,
        r.text_sha256,
        r.structured_min_months,
        r.structured_availability,

        -- Spatial & surrounding transit/amenity fields
        loc.serving_geom,
        loc.serving_lat AS lat,
        loc.serving_lon AS lon,
        loc.location_confidence,
        loc.city_name,
        loc.kecamatan_name,
        loc.kelurahan_name,
        sur.nearest_rail_stop_id,
        sur.nearest_rail_stop_name,
        sur.nearest_rail_network,
        sur.nearest_rail_distance_m,
        sur.nearest_brt_stop_name,
        sur.nearest_brt_distance_m,
        sur.nearest_minimarket_m,
        sur.nearest_supermarket_m,
        sur.nearest_gym_m,
        sur.nearest_gym_name,
        sur.nearest_mall_m,
        sur.nearest_mall_name,
        sur.nearest_laundry_m,
        sur.nearest_healthcare_m,
        sur.food_places_within_300m,

        -- Financial & contract summary columns
        r.price_box_raw,
        clm.ordinary_rent_idr,
        clm.promo_price_idr,
        clm.billing_period,
        clm.price_period_stated,
        r.is_from_price,
        clm.rent_claim_method,
        clm.deposit_idr,
        clm.min_commitment_months,
        clm.min_commitment_status,
        clm.electricity_treatment,
        clm.water_treatment,
        clm.has_private_bathroom,
        clm.advertised_availability,
        clm.conflicting_fields,
        sm.summary_text,
        r.redacted_text,
        r.building_details,
        r.room_details
    FROM rooms AS r
    INNER JOIN locations AS loc
        ON loc.source_id = r.source_id
       AND loc.source_room_key = r.source_room_key
    INNER JOIN surroundings AS sur
        ON sur.source_id = r.source_id
       AND sur.source_room_key = r.source_room_key
    INNER JOIN claims AS clm
        ON clm.source_id = r.source_id
       AND clm.source_room_key = r.source_room_key
    INNER JOIN resolved AS res
        ON res.source_id = r.source_id
       AND res.source_room_key = r.source_room_key
    LEFT JOIN active_summaries AS sm
        ON sm.input_digest = r.text_sha256
    WHERE clm.ordinary_rent_idr IS NOT NULL
      AND clm.ordinary_rent_idr >= {{ var('min_valid_rent_idr', 100000) }}
      AND clm.billing_period IN ('month', 'year')
      AND NOT (clm.billing_period = 'month' AND clm.has_private_bathroom IS FALSE AND clm.ordinary_rent_idr >= {{ var('max_shared_bathroom_rent_idr') }})
      AND COALESCE(r.ad_changed_on >= r.observed_at::date - {{ var('outdated_ad_days', 730) }}, TRUE)
      AND clm.has_prompt_injection = FALSE
      AND NULLIF(BTRIM(r.canonical_url), '') IS NOT NULL
),

-- The same room advertised again, on this site or another, is one offer with a second link.
one_per_room AS (
    SELECT
        e.*,
        FIRST_VALUE(source_id || ':' || source_building_key) OVER (
            PARTITION BY canonical_room_type_id
            ORDER BY serving_geom IS NULL, LENGTH(redacted_text) DESC, offer_id
        ) AS lead_ad,
        COALESCE((
            SELECT JSONB_AGG(JSONB_BUILD_OBJECT('source', o.source_id, 'url', o.canonical_url) ORDER BY o.offer_id)
            FROM eligible_rows AS o
            WHERE o.canonical_room_type_id = e.canonical_room_type_id
              AND (o.source_id, o.source_building_key) <> (e.source_id, e.source_building_key)
        ), '[]'::jsonb) AS also
    FROM eligible_rows AS e
)

SELECT
    offer_id,
    source_id,
    source_room_key,
    source_building_key,
    capture_id,
    canonical_property_id,
    canonical_room_type_id,
    resolution_status,
    canonical_url,
    observed_at,
    building_title,
    room_variant_label,
    photo_url,
    gender_policy,
    advertised_area_raw,
    serving_geom,
    lat,
    lon,
    location_confidence,
    city_name,
    kecamatan_name,
    kelurahan_name,
    nearest_rail_stop_id,
    nearest_rail_stop_name,
    nearest_rail_network,
    nearest_rail_distance_m,
    nearest_brt_stop_name,
    nearest_brt_distance_m,
    nearest_minimarket_m,
    nearest_supermarket_m,
    nearest_gym_m,
    nearest_gym_name,
    nearest_mall_m,
    nearest_mall_name,
    nearest_laundry_m,
    nearest_healthcare_m,
    food_places_within_300m,
    ordinary_rent_idr,
    promo_price_idr,
    billing_period,
    price_period_stated,
    is_from_price,
    rent_claim_method,
    deposit_idr,
    min_commitment_months,
    electricity_treatment,
    water_treatment,
    has_private_bathroom,
    advertised_availability,
    conflicting_fields,
    summary_text,
    -- Photos, facilities and rules for the Detail page: {has, size, photos} and {shared, rules, photos}.
    building_details,
    room_details,
    -- The facts an offer is built from. Python turns them into the cited OfferBundle, in one place.
    JSONB_BUILD_OBJECT(
        'id', offer_id,
        'source', source_id,
        'url', canonical_url,
        'observed_at', observed_at,
        'title', CONCAT_WS(', ', COALESCE(building_title, 'Kost'), room_variant_label),
        'area', COALESCE(kecamatan_name, advertised_area_raw),
        'gender', gender_policy,
        'lat', lat,
        'lon', lon,
        'price_idr', ordinary_rent_idr,
        'promo_idr', CASE WHEN promo_price_idr < ordinary_rent_idr THEN promo_price_idr END,
        'price_period', billing_period,
        'price_period_stated', price_period_stated,
        'from_price', is_from_price,
        'minimum_months', structured_min_months,
        'availability', structured_availability,
        'also', also,
        'text', redacted_text
    ) AS listing
FROM one_per_room
WHERE source_id || ':' || source_building_key = lead_ad
