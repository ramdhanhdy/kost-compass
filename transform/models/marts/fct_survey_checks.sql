{{ config(materialized='table') }}

-- What reviewers complained about, per kost: the things to look at during a visit.
WITH reviews AS (
    -- The same review can come from two services.
    SELECT DISTINCT ON (m.canonical_property_id, r.written_on, LEFT(r.review_text, 80))
        m.canonical_property_id, r.review_key, r.written_on
    FROM {{ ref('int_places__matched') }} AS m
    INNER JOIN {{ source('raw', 'google_reviews') }} AS r ON r.place_key = m.place_key
    WHERE r.written_on >= CURRENT_DATE - {{ var('review_days') }}
    ORDER BY m.canonical_property_id, r.written_on, LEFT(r.review_text, 80), r.review_key
),

read AS (
    SELECT DISTINCT ON (v.canonical_property_id, v.review_key, f.topic)
        v.canonical_property_id, v.review_key, v.written_on, f.topic, f.probability
    FROM reviews AS v
    INNER JOIN {{ source('raw', 'review_findings') }} AS f ON f.review_key = v.review_key
    ORDER BY v.canonical_property_id, v.review_key, f.topic, f.read_at DESC
)

SELECT
    canonical_property_id,
    topic,
    COUNT(*) FILTER (WHERE probability >= {{ var('complaint_cutoff') }}) AS mentions,
    MAX(written_on) FILTER (WHERE probability >= {{ var('complaint_cutoff') }}) AS last_written,
    COUNT(*) AS reviews_read
FROM read
GROUP BY 1, 2
HAVING COUNT(*) FILTER (WHERE probability >= {{ var('complaint_cutoff') }}) > 0
