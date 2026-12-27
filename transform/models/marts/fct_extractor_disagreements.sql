{{ config(materialized='table') }}

WITH verified_claims AS (
    SELECT
        claim_uid,
        text_sha256,
        provider,
        provider_version,
        task,
        field,
        raw_quote,
        normalized_value,
        confidence,
        extracted_at
    FROM {{ source('raw', 'extracted_claims') }}
    WHERE span_verified = TRUE
      AND has_instructions = FALSE
      AND normalized_value IS NOT NULL
),

tier1_rules AS (
    SELECT *
    FROM verified_claims
    WHERE provider = 'rules'
),

other_providers AS (
    SELECT *
    FROM verified_claims
    WHERE provider <> 'rules'
),

disagreements AS (
    SELECT
        t1.text_sha256,
        t1.task,
        t1.field,
        t1.provider AS baseline_provider,
        t1.provider_version AS baseline_version,
        t1.normalized_value AS baseline_value,
        t1.raw_quote AS baseline_quote,
        op.provider AS challenger_provider,
        op.provider_version AS challenger_version,
        op.normalized_value AS challenger_value,
        op.raw_quote AS challenger_quote,
        op.confidence AS challenger_confidence,
        REGEXP_REPLACE(LOWER(BTRIM(COALESCE(op.raw_quote, t1.raw_quote, ''))), '[0-9]+', '<num>', 'g') AS normalized_quote_pattern,
        GREATEST(t1.extracted_at, op.extracted_at) AS observed_at
    FROM tier1_rules AS t1
    INNER JOIN other_providers AS op
        ON op.text_sha256 = t1.text_sha256
       AND op.task = t1.task
       AND op.field = t1.field
    WHERE t1.normalized_value::text <> op.normalized_value::text
)

SELECT
    text_sha256,
    task,
    field,
    baseline_provider,
    baseline_version,
    baseline_value,
    baseline_quote,
    challenger_provider,
    challenger_version,
    challenger_value,
    challenger_quote,
    challenger_confidence,
    normalized_quote_pattern,
    COUNT(*) OVER (PARTITION BY field, normalized_quote_pattern) AS pattern_frequency,
    observed_at
FROM disagreements
