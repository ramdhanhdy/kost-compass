{{ config(materialized='table') }}

-- The newest look at the place decides, also when Google no longer shows a rating there.
WITH seen AS (
    SELECT m.canonical_property_id, m.metres, m.pin_lat, m.pin_lon, m.matched_by, g.*
    FROM {{ ref('int_places__matched') }} AS m
    INNER JOIN {{ source('raw', 'google_places') }} AS g ON g.place_key = m.place_key
),

counted AS (
    SELECT DISTINCT ON (canonical_property_id) canonical_property_id, reviews
    FROM seen
    WHERE reviews IS NOT NULL
    ORDER BY canonical_property_id, as_of DESC, reviews DESC
)

SELECT DISTINCT ON (s.canonical_property_id)
    s.canonical_property_id,
    s.name AS google_name,
    s.rating::double precision AS rating,
    c.reviews,
    s.as_of,
    s.metres,
    s.pin_lat,
    s.pin_lon,
    s.matched_by
FROM seen AS s
LEFT JOIN counted AS c ON c.canonical_property_id = s.canonical_property_id
ORDER BY s.canonical_property_id, s.as_of DESC, s.rating IS NULL, s.reviews DESC NULLS LAST, s.place_key
