{{ config(materialized='table') }}

WITH rooms AS (
    SELECT
        source_id,
        source_room_key,
        capture_id,
        text_sha256,
        price_idr,
        promo_price_idr,
        billing_period,
        price_period_stated,
        structured_min_months,
        structured_availability
    FROM {{ ref('int_rooms__latest_per_source') }}
),

routing AS (
    SELECT
        task,
        field,
        tier,
        active_provider,
        active_version,
        min_confidence
    FROM {{ ref('active_provider_routing') }}
    WHERE active_provider <> 'none'
),

-- Track prompt injection flags across any claim for a text_sha256
injection_flags AS (
    SELECT
        text_sha256,
        BOOL_OR(has_instructions) AS has_prompt_injection
    FROM {{ source('raw', 'extracted_claims') }}
    GROUP BY text_sha256
),

-- Strictly isolate active serving claims through active_provider_routing
-- and enforce financial/availability guardrails:
--   1. rent_ordinary & rent_promo NEVER come from text providers.
--   2. classify is disabled for availability.
--   3. classify claims must meet routing.min_confidence (default >= 0.90).
--   4. Only span_verified = TRUE and has_instructions = FALSE claims enter reconciliation.
active_valid_claims AS (
    SELECT
        r.source_id,
        r.source_room_key,
        c.claim_uid,
        c.text_sha256,
        c.provider,
        c.provider_version,
        rt.tier,
        c.task,
        CASE
            WHEN c.task = 'classify' AND c.field = 'electricity' THEN 'electricity_billing'
            WHEN c.task = 'classify' AND c.field = 'bathroom' THEN 'private_bathroom'
            ELSE c.field
        END AS canonical_field,
        c.raw_quote,
        c.span_start,
        c.span_end,
        CASE
            WHEN c.task = 'classify' AND c.field = 'bathroom' AND c.normalized_value #>> '{}' = 'private' THEN 'true'::jsonb
            WHEN c.task = 'classify' AND c.field = 'bathroom' AND c.normalized_value #>> '{}' = 'shared' THEN 'false'::jsonb
            ELSE c.normalized_value
        END AS normalized_value,
        c.unit,
        c.value_bound,
        c.confidence
    FROM rooms AS r
    INNER JOIN {{ source('raw', 'extracted_claims') }} AS c
        ON c.text_sha256 = r.text_sha256
    INNER JOIN routing AS rt
        ON rt.task = c.task
       AND rt.field = c.field
       AND rt.active_provider = c.provider
       AND rt.active_version = c.provider_version
    WHERE c.span_verified = TRUE
      AND c.has_instructions = FALSE
      AND c.field NOT IN ('rent_ordinary', 'rent_promo')
      AND NOT (c.task = 'classify' AND c.field = 'availability')
      AND (c.task <> 'classify' OR COALESCE(c.confidence, 1.000) >= rt.min_confidence)
      AND c.normalized_value IS NOT NULL
),

-- Group per (source_id, source_room_key, canonical_field) to detect conflicts across active providers
field_reconciled AS (
    SELECT
        source_id,
        source_room_key,
        canonical_field,
        COUNT(DISTINCT normalized_value::text) AS distinct_value_count,
        CASE
            WHEN COUNT(DISTINCT normalized_value::text) > 1 THEN 'conflicting'
            ELSE 'observed'
        END AS field_status,
        CASE
            WHEN COUNT(DISTINCT normalized_value::text) > 1 THEN NULL::jsonb
            ELSE (ARRAY_AGG(normalized_value ORDER BY tier ASC, claim_uid ASC))[1]
        END AS resolved_value,
        ARRAY_AGG(claim_uid ORDER BY tier ASC, claim_uid ASC) AS claim_ids,
        JSONB_AGG(
            JSONB_BUILD_OBJECT(
                'claim_uid', claim_uid,
                'field', canonical_field,
                'provider', provider,
                'provider_version', provider_version,
                'task', task,
                'raw_quote', raw_quote,
                'span_start', span_start,
                'span_end', span_end,
                'normalized_value', normalized_value,
                'unit', unit,
                'value_bound', value_bound
            )
            ORDER BY tier ASC, claim_uid ASC
        ) AS claims_json
    FROM active_valid_claims
    GROUP BY source_id, source_room_key, canonical_field
),

pivoted AS (
    SELECT
        source_id,
        source_room_key,
        MAX(CASE WHEN canonical_field = 'electricity_billing' THEN resolved_value #>> '{}' END) AS text_electricity_billing,
        MAX(CASE WHEN canonical_field = 'electricity_billing' THEN field_status END) AS electricity_status,
        MAX(CASE WHEN canonical_field = 'water_billing' THEN resolved_value #>> '{}' END) AS text_water_billing,
        MAX(CASE WHEN canonical_field = 'deposit' AND field_status <> 'conflicting' AND (resolved_value #>> '{}') ~ '^[0-9]+$'
                 THEN (resolved_value #>> '{}')::bigint END) AS deposit_idr,
        MAX(CASE WHEN canonical_field = 'deposit' THEN field_status END) AS deposit_status,
        MAX(CASE WHEN canonical_field = 'minimum_commitment' AND field_status <> 'conflicting' AND (resolved_value #>> '{}') ~ '^[0-9]+$'
                 THEN (resolved_value #>> '{}')::integer END) AS text_min_months,
        MAX(CASE WHEN canonical_field = 'minimum_commitment' THEN field_status END) AS text_min_months_status,
        MAX(CASE WHEN canonical_field = 'minimum_commitment' THEN claim_ids END) AS text_min_months_claim_ids,
        BOOL_OR(CASE WHEN canonical_field = 'private_bathroom' AND field_status <> 'conflicting'
                     THEN (resolved_value #>> '{}')::boolean END) AS text_private_bathroom,
        MAX(CASE WHEN canonical_field = 'private_bathroom' THEN field_status END) AS private_bathroom_status,
        BOOL_OR(CASE WHEN canonical_field = 'facility' AND LOWER(COALESCE(claims_json::text, '')) ~ 'air_conditioning|\bac\b'
                     THEN TRUE END) AS text_has_ac,
        BOOL_OR(CASE WHEN canonical_field = 'facility' AND LOWER(COALESCE(claims_json::text, '')) ~ 'internet|wi-?fi'
                     THEN TRUE END) AS text_has_internet,
        MAX(CASE WHEN canonical_field = 'availability' THEN resolved_value #>> '{}' END) AS text_availability,
        MAX(CASE WHEN canonical_field = 'availability' THEN field_status END) AS text_availability_status,
        ARRAY_REMOVE(ARRAY_AGG(CASE WHEN field_status = 'conflicting' THEN canonical_field END), NULL) AS conflicting_fields,
        COALESCE(
            JSONB_OBJECT_AGG(canonical_field, JSONB_BUILD_OBJECT('status', field_status, 'value', resolved_value, 'claim_ids', claim_ids, 'claims', claims_json)),
            '{}'::jsonb
        ) AS reconciled_claims_json
    FROM field_reconciled
    GROUP BY source_id, source_room_key
)

SELECT
    r.source_id,
    r.source_room_key,
    r.text_sha256,
    COALESCE(inf.has_prompt_injection, FALSE) AS has_prompt_injection,

    -- Structured rent authority (free text rent is never accepted)
    r.price_idr AS ordinary_rent_idr,
    r.promo_price_idr,
    r.billing_period,
    r.price_period_stated,
    'structured_price_box'::text AS rent_claim_method,

    -- Reconciled electricity & water treatment
    CASE
        WHEN p.electricity_status = 'conflicting' THEN 'conflicting'
        WHEN p.text_electricity_billing IN ('included', 'separate', 'capped') THEN p.text_electricity_billing
        ELSE 'unknown'
    END AS electricity_treatment,
    COALESCE(p.electricity_status, 'unknown') AS electricity_status,
    COALESCE(p.text_water_billing, 'unknown') AS water_treatment,

    -- Deposit
    p.deposit_idr,
    COALESCE(p.deposit_status, 'unknown') AS deposit_status,

    -- Minimum commitment: retain the longer of structured form minimum and verified owner text
    CASE
        WHEN p.text_min_months_status = 'conflicting' THEN NULL::integer
        WHEN r.structured_min_months IS NOT NULL AND p.text_min_months IS NOT NULL
            THEN GREATEST(r.structured_min_months, p.text_min_months)
        ELSE COALESCE(p.text_min_months, r.structured_min_months)
    END AS min_commitment_months,
    CASE
        WHEN p.text_min_months_status = 'conflicting' THEN 'conflicting'
        WHEN r.structured_min_months IS NOT NULL AND p.text_min_months IS NOT NULL AND p.text_min_months > r.structured_min_months THEN 'inferred'
        WHEN r.structured_min_months IS NOT NULL OR p.text_min_months IS NOT NULL THEN 'observed'
        ELSE 'unknown'
    END AS min_commitment_status,
    COALESCE(p.text_min_months_claim_ids, ARRAY[]::text[]) AS min_commitment_claim_ids,

    -- Facilities
    p.text_has_ac AS has_ac,
    CASE
        WHEN p.private_bathroom_status = 'conflicting' THEN NULL::boolean
        ELSE p.text_private_bathroom
    END AS has_private_bathroom,
    p.text_has_internet AS has_internet,

    -- Availability (structured badge or verified text room-vacancy claim)
    CASE
        WHEN p.text_availability_status = 'conflicting' THEN 'conflicting'
        WHEN r.structured_availability IN ('available', 'full') THEN r.structured_availability
        WHEN p.text_availability IN ('available', 'full') THEN p.text_availability
        ELSE 'unknown'
    END AS advertised_availability,
    CASE
        WHEN p.text_availability_status = 'conflicting' THEN 'conflicting'
        WHEN r.structured_availability IN ('available', 'full') OR p.text_availability IN ('available', 'full') THEN 'observed'
        ELSE 'unknown'
    END AS availability_status,

    COALESCE(p.conflicting_fields, ARRAY[]::text[]) AS conflicting_fields,
    COALESCE(p.reconciled_claims_json, '{}'::jsonb) AS reconciled_claims_json
FROM rooms AS r
LEFT JOIN injection_flags AS inf
    ON inf.text_sha256 = r.text_sha256
LEFT JOIN pivoted AS p
    ON p.source_id = r.source_id
   AND p.source_room_key = r.source_room_key
