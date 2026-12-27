{{ config(materialized='table') }}

WITH runs AS (
    SELECT *
    FROM {{ source('raw', 'evidence_runs') }}
),

active_providers AS (
    SELECT DISTINCT
        task,
        active_provider AS provider,
        active_version AS provider_version
    FROM {{ ref('active_provider_routing') }}
    WHERE active_provider <> 'none'
),

claim_stats AS (
    SELECT
        replay_key,
        COUNT(*) AS total_claims,
        COUNT(*) FILTER (WHERE span_verified = TRUE) AS verified_claims
    FROM {{ source('raw', 'extracted_claims') }}
    GROUP BY replay_key
),

summary_stats AS (
    SELECT
        replay_key,
        CASE WHEN summary_verified THEN 1 ELSE 0 END AS verified_summary
    FROM {{ source('raw', 'extracted_summaries') }}
)

SELECT
    r.task,
    r.provider,
    r.model,
    r.provider_version,
    (ap.provider IS NOT NULL) AS is_active_serving,
    COUNT(*) AS total_runs,
    COUNT(*) FILTER (WHERE r.status = 'succeeded') AS succeeded_runs,
    ROUND(AVG(CASE WHEN r.attempts > 1 THEN 1.0 ELSE 0.0 END)::numeric, 4) AS retry_rate,
    CASE
        WHEN COALESCE(SUM(cs.total_claims), 0) > 0
        THEN ROUND((SUM(cs.verified_claims)::numeric / SUM(cs.total_claims)::numeric), 4)
        ELSE NULL::numeric
    END AS span_verified_rate,
    CASE
        WHEN r.task = 'summarize' AND COUNT(ss.replay_key) > 0
        THEN ROUND(AVG(ss.verified_summary)::numeric, 4)
        ELSE NULL::numeric
    END AS summary_verified_rate,
    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY r.elapsed_ms) AS p50_elapsed_ms,
    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY r.elapsed_ms) AS p95_elapsed_ms,
    COALESCE(SUM(r.cost_usd), 0)::numeric(12,6) AS total_cost_usd,
    CASE
        WHEN r.task = 'summarize' THEN COALESCE(SUM(ss.verified_summary), 0)::bigint
        ELSE COALESCE(SUM(cs.verified_claims), 0)::bigint
    END AS verified_outputs,
    CASE
        WHEN (
            CASE
                WHEN r.task = 'summarize' THEN COALESCE(SUM(ss.verified_summary), 0)
                ELSE COALESCE(SUM(cs.verified_claims), 0)
            END
        ) > 0
        THEN ROUND(
            (COALESCE(SUM(r.cost_usd), 0) * 1000.0 /
                CASE
                    WHEN r.task = 'summarize' THEN SUM(ss.verified_summary)
                    ELSE SUM(cs.verified_claims)
                END
            )::numeric,
            4
        )
        ELSE NULL::numeric
    END AS usd_per_1000_verified_outputs
FROM runs AS r
LEFT JOIN active_providers AS ap
    ON ap.task = r.task
   AND ap.provider = r.provider
   AND ap.provider_version = r.provider_version
LEFT JOIN claim_stats AS cs
    ON cs.replay_key = r.replay_key
LEFT JOIN summary_stats AS ss
    ON ss.replay_key = r.replay_key
GROUP BY
    r.task,
    r.provider,
    r.model,
    r.provider_version,
    (ap.provider IS NOT NULL)
