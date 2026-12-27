{{ config(
    materialized='table',
    post_hook=[
        "CREATE INDEX IF NOT EXISTS idx_fct_active_offers_geom ON {{ this }} USING GIST (serving_geom)",
        "CREATE INDEX IF NOT EXISTS idx_fct_active_offers_gender_price ON {{ this }} (gender_policy, ordinary_rent_idr)",
        "CREATE INDEX IF NOT EXISTS idx_fct_active_offers_h3 ON {{ this }} (h3_res9_index)"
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
        r.text_sha256,

        -- Spatial & surrounding transit/amenity fields
        loc.serving_geom,
        loc.serving_lat AS lat,
        loc.serving_lon AS lon,
        sur.h3_res9_index,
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
        clm.has_ac,
        clm.has_private_bathroom,
        clm.has_internet,
        clm.advertised_availability,
        clm.conflicting_fields,
        clm.reconciled_claims_json,
        sm.summary_text,
        r.redacted_text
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
      AND clm.has_prompt_injection = FALSE
      AND NULLIF(BTRIM(r.canonical_url), '') IS NOT NULL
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
    gender_policy,
    advertised_area_raw,
    serving_geom,
    lat,
    lon,
    h3_res9_index,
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
    has_ac,
    has_private_bathroom,
    has_internet,
    advertised_availability,
    conflicting_fields,
    summary_text,
    -- Pre-serialized OfferBundle base ready for FastAPI to attach live commute Route
    JSONB_BUILD_OBJECT(
        'contract_version', '1.0',
        'data_kind', 'real',
        'offer', JSONB_BUILD_OBJECT(
            'offer_id', offer_id,
            'version', 1,
            'room_type_id', canonical_room_type_id,
            'observation_id', 'obs-' || capture_id,
            'source_offer_key', canonical_url,
            'billing_interval', JSONB_BUILD_OBJECT(
                'months', CASE WHEN billing_period = 'year' THEN 12 ELSE 1 END,
                'status', CASE WHEN price_period_stated THEN 'observed' ELSE 'inferred' END,
                'claim_ids', JSONB_BUILD_ARRAY('clm-' || offer_id || '-rent')
            ),
            'charges', JSONB_BUILD_ARRAY(
                JSONB_BUILD_OBJECT(
                    'charge_id', offer_id || '-rent',
                    'offer_version', 1,
                    'category', 'rent',
                    'treatment', 'payable',
                    'amount_idr', ordinary_rent_idr,
                    'cadence', CASE WHEN billing_period = 'year' THEN 'per_interval' ELSE 'monthly' END,
                    'due_at', 'signing',
                    'status', CASE WHEN price_period_stated THEN 'observed' ELSE 'inferred' END,
                    'claim_ids', JSONB_BUILD_ARRAY('clm-' || offer_id || '-rent')
                )
            ),
            'minimum_commitment', JSONB_BUILD_OBJECT(
                'months', min_commitment_months,
                'status', min_commitment_status
            ),
            'availability', JSONB_BUILD_OBJECT(
                'state', CASE WHEN advertised_availability IN ('available', 'full') THEN advertised_availability ELSE 'unknown' END,
                'status', CASE WHEN advertised_availability IN ('available', 'full') THEN 'observed' ELSE 'unknown' END
            )
        ),
        'observations', JSONB_BUILD_ARRAY(
            JSONB_BUILD_OBJECT(
                'observation_id', 'obs-' || capture_id,
                'source_id', source_id,
                'source_record_key', source_room_key,
                'canonical_url', canonical_url,
                'observed_at', observed_at,
                'content_digest', text_sha256,
                'language', 'id',
                'data_kind', 'real'
            )
        ),
        'property', JSONB_BUILD_OBJECT(
            'property_id', canonical_property_id,
            'display_name', COALESCE(building_title, offer_id),
            'area', COALESCE(kecamatan_name, advertised_area_raw),
            'location_id', CASE WHEN serving_geom IS NOT NULL THEN 'loc-' || canonical_property_id ELSE NULL END,
            'resolution_status', resolution_status
        ),
        'room_type', JSONB_BUILD_OBJECT(
            'room_type_id', canonical_room_type_id,
            'property_id', canonical_property_id,
            'room_label', COALESCE(room_variant_label, building_title, 'Kost')
        ),
        'location', CASE
            WHEN serving_geom IS NOT NULL THEN JSONB_BUILD_OBJECT(
                'location_id', 'loc-' || canonical_property_id,
                'lat', lat,
                'lon', lon,
                'precision', 'property',
                'location_confidence', location_confidence,
                'source', source_id
            )
            ELSE NULL
        END,
        'routes', '[]'::jsonb,
        'claims', JSONB_BUILD_ARRAY(
            JSONB_BUILD_OBJECT(
                'claim_id', 'clm-' || offer_id || '-rent',
                'observation_id', 'obs-' || capture_id,
                'subject_id', offer_id,
                'field', 'rent_ordinary',
                'raw_value', COALESCE(price_box_raw, ordinary_rent_idr::text),
                'normalized_value', ordinary_rent_idr,
                'unit', CASE WHEN billing_period = 'year' THEN 'idr_per_year' ELSE 'idr_per_month' END,
                'status', CASE WHEN price_period_stated THEN 'observed' ELSE 'inferred' END,
                'method', rent_claim_method
            )
        ),
        'reconciled_claims', reconciled_claims_json
    ) AS offer_bundle_base
FROM eligible_rows
