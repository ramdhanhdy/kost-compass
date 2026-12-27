{{ config(materialized='table') }}

WITH rooms AS (
    SELECT
        source_id,
        source_room_key,
        source_building_key,
        capture_id,
        advertised_area_raw,
        advertised_subarea_raw,
        streets,
        raw_lat_token,
        raw_lon_token,
        parsed_lat,
        parsed_lon,
        CASE
            WHEN parsed_lat IS NOT NULL AND parsed_lon IS NOT NULL
            THEN ST_SetSRID(ST_MakePoint(parsed_lon, parsed_lat), 4326)::geography
            ELSE NULL::geography
        END AS raw_point
    FROM {{ ref('int_rooms__latest_per_source') }}
),

admin_areas AS (
    SELECT
        admin_id,
        province_name,
        city_name,
        kecamatan_name,
        kelurahan_name,
        geom,
        centroid
    FROM {{ source('raw', 'admin_polygons') }}
),

matched_claimed AS (
    SELECT
        r.*,
        claimed.admin_id AS claimed_admin_id,
        claimed.city_name AS claimed_city_name,
        claimed.kecamatan_name AS claimed_kecamatan_name,
        claimed.kelurahan_name AS claimed_kelurahan_name,
        claimed.geom AS claimed_geom,
        claimed.centroid AS claimed_district_centroid
    FROM rooms AS r
    LEFT JOIN LATERAL (
        SELECT
            a.admin_id,
            a.city_name,
            a.kecamatan_name,
            a.kelurahan_name,
            a.geom,
            a.centroid
        FROM admin_areas AS a
        WHERE NULLIF(BTRIM(r.advertised_area_raw), '') IS NOT NULL
          AND (
              LOWER(BTRIM(r.advertised_area_raw)) = LOWER(BTRIM(a.kecamatan_name))
              OR (a.kelurahan_name IS NOT NULL AND LOWER(BTRIM(r.advertised_area_raw)) = LOWER(BTRIM(a.kelurahan_name)))
              OR LOWER(r.advertised_area_raw) LIKE '%' || LOWER(BTRIM(a.kecamatan_name)) || '%'
          )
        ORDER BY
            CASE
                WHEN LOWER(BTRIM(r.advertised_area_raw)) = LOWER(BTRIM(a.kecamatan_name)) THEN 1  -- sites name the district
                WHEN LOWER(BTRIM(r.advertised_area_raw)) = LOWER(BTRIM(a.kelurahan_name)) THEN 2
                ELSE 3
            END,
            a.kelurahan_name IS NOT NULL,  -- a district name means the whole district
            ST_Distance(a.geom, r.raw_point),  -- one name can exist in two cities
            a.admin_id
        LIMIT 1
    ) AS claimed ON TRUE
),

-- The street written in the ad, against the same street on the map. Checked on 46 pins that Google Maps confirms:
-- every one lies within 150 m of its written street, and wrong pins start beyond 500 m.
on_street AS MATERIALIZED (
    SELECT
        m.*,
        near.metres AS own_street_m,
        wide.metres AS wide_street_m,
        named.places AS street_places,
        named.reach_m AS street_reach_m,
        named.middle AS street_middle
    FROM matched_claimed AS m
    LEFT JOIN LATERAL (
        SELECT MIN(ST_Distance(s.geom, m.raw_point)) AS metres
        FROM jsonb_array_elements_text(COALESCE(m.streets -> 'exact', '[]') || COALESCE(m.streets -> 'hint', '[]')) AS k(street_key)
        INNER JOIN {{ source('raw', 'osm_streets') }} AS s USING (street_key)
    ) AS near ON m.raw_point IS NOT NULL
    LEFT JOIN LATERAL (
        SELECT MIN(ST_Distance(s.geom, m.raw_point)) AS metres
        FROM jsonb_array_elements_text(m.streets -> 'wide') AS k(street_key)
        INNER JOIN {{ source('raw', 'osm_streets') }} AS s USING (street_key)
        WHERE ST_DWithin(s.geom::geometry, m.claimed_geom::geometry, 0.0045)  -- 500 m, a hundred times faster than on the globe
    ) AS wide ON m.raw_point IS NOT NULL
    LEFT JOIN LATERAL (
        SELECT a.geom::geometry AS geom
        FROM admin_areas AS a
        WHERE LOWER(a.kelurahan_name) = LOWER(BTRIM(m.advertised_subarea_raw))
          AND LOWER(a.kelurahan_name) <> LOWER(a.kecamatan_name)  -- then the owner only repeated the district
          AND ST_Contains(a.geom::geometry, m.raw_point::geometry)
        LIMIT 1
    ) AS agreed ON TRUE  -- the ad and its pin name the same kelurahan: a namesake street elsewhere does not outvote them
    LEFT JOIN LATERAL (
        SELECT COUNT(*) AS places, MIN(s.reach_m) AS reach_m, (ARRAY_AGG(s.middle))[1] AS middle
        FROM jsonb_array_elements_text(m.streets -> 'exact') WITH ORDINALITY AS k(street_key, nth)
        INNER JOIN {{ source('raw', 'osm_streets') }} AS s USING (street_key)
        WHERE ST_DWithin(s.geom::geometry, m.claimed_geom::geometry, 0.0045)
          AND COALESCE(ST_DWithin(s.geom::geometry, agreed.geom, 0.0045), TRUE)
        GROUP BY k.nth
        ORDER BY k.nth  -- the best reading that exists in this district
        LIMIT 1
    ) AS named ON TRUE
),

located AS (
    SELECT
        *,
        CASE
            WHEN own_street_m <= {{ var('pin_on_street_meters', 250) }}
                 AND (claimed_geom IS NULL OR ST_DWithin(claimed_geom, raw_point, 3000)) THEN 'verified_point'
            WHEN street_places = 1 AND street_reach_m <= {{ var('short_street_meters', 250) }} THEN 'street_point'
            WHEN raw_point IS NULL THEN 'malformed_or_missing'
            WHEN claimed_geom IS NOT NULL AND NOT ST_DWithin(claimed_geom, raw_point, {{ var('border_buffer_meters', 750) }}) THEN 'district_mismatch'
            WHEN street_places > 0 OR wide_street_m > 500 THEN 'street_mismatch'
            WHEN claimed_geom IS NOT NULL AND ST_Contains(claimed_geom::geometry, raw_point::geometry) THEN 'verified_point'
            WHEN claimed_geom IS NOT NULL THEN 'border_buffer'
            ELSE 'verified_point'
        END AS checked
    FROM on_street
),

placed AS MATERIALIZED (  -- otherwise every border below works the rules out again
    SELECT
        l.*,
        CASE
            WHEN l.checked = 'street_point' THEN l.street_middle
            WHEN l.checked IN ('verified_point', 'border_buffer') THEN l.raw_point
        END AS point
    FROM located AS l
),

classified AS (
    SELECT
        p.*,
        COALESCE(actual.city_name, p.claimed_city_name) AS city_name,
        COALESCE(actual.kecamatan_name, p.claimed_kecamatan_name, p.advertised_area_raw) AS kecamatan_name,
        COALESCE(actual.kelurahan_name, p.claimed_kelurahan_name) AS kelurahan_name,
        CASE WHEN p.claimed_geom IS NULL AND p.checked = 'verified_point' AND actual.admin_id IS NULL
             THEN 'district_mismatch' ELSE p.checked END AS location_confidence
    FROM placed AS p
    LEFT JOIN LATERAL (
        SELECT
            a.admin_id,
            a.city_name,
            a.kecamatan_name,
            a.kelurahan_name
        FROM admin_areas AS a
        WHERE p.point IS NOT NULL
          AND ST_Contains(a.geom::geometry, p.point::geometry)
        ORDER BY a.kelurahan_name IS NULL, a.admin_id
        LIMIT 1
    ) AS actual ON TRUE
)

SELECT
    source_id,
    source_room_key,
    source_building_key,
    capture_id,
    advertised_area_raw,
    raw_lat_token,
    raw_lon_token,
    parsed_lat,
    parsed_lon,
    location_confidence,
    CASE WHEN location_confidence <> 'district_mismatch' THEN point END AS serving_geom,
    CASE WHEN location_confidence <> 'district_mismatch' THEN ST_Y(point::geometry) END AS serving_lat,
    CASE WHEN location_confidence <> 'district_mismatch' THEN ST_X(point::geometry) END AS serving_lon,
    claimed_district_centroid,
    city_name,
    kecamatan_name,
    kelurahan_name,
    CASE WHEN raw_point IS NOT NULL AND claimed_geom IS NOT NULL
         THEN ROUND(ST_Distance(claimed_geom, raw_point)::numeric, 1) END AS distance_to_claimed_district_m,
    ROUND(own_street_m::numeric, 1) AS distance_to_own_street_m
FROM classified
