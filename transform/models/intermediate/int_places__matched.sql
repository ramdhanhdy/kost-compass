{{ config(materialized='table') }}

-- Places are matched to an ad, not to a kost: when ads merge into one kost, its matches come along.
WITH ads AS (
    SELECT DISTINCT r.canonical_url AS ad_url, p.canonical_property_id
    FROM {{ ref('int_rooms__latest_per_source') }} AS r
    INNER JOIN {{ ref('int_properties__resolved') }} AS p
        ON p.source_id = r.source_id AND p.source_room_key = r.source_room_key
)

SELECT DISTINCT ON (a.canonical_property_id, m.place_key)
    a.canonical_property_id,
    m.place_key,
    m.metres,
    m.pin_lat,
    m.pin_lon,
    m.matched_by
FROM {{ source('raw', 'place_matches') }} AS m
INNER JOIN ads AS a ON a.ad_url = m.ad_url
ORDER BY a.canonical_property_id, m.place_key, m.matched_at DESC
