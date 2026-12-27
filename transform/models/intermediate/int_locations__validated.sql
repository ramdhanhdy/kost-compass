{{ config(materialized='table') }}

WITH rooms AS (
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
        claimed.centroid AS claimed_district_centroid,
        actual.admin_id AS actual_admin_id,
        actual.city_name AS actual_city_name,
        actual.kecamatan_name AS actual_kecamatan_name,
        actual.kelurahan_name AS actual_kelurahan_name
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
    LEFT JOIN LATERAL (
        SELECT
            a.admin_id,
            a.city_name,
            a.kecamatan_name,
            a.kelurahan_name
        FROM admin_areas AS a
        WHERE r.raw_point IS NOT NULL
          AND ST_Contains(a.geom::geometry, r.raw_point::geometry)
        ORDER BY a.kelurahan_name IS NULL, a.admin_id
        LIMIT 1
    ) AS actual ON TRUE
),

classified AS (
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
        raw_point,
        claimed_admin_id,
        claimed_district_centroid,
        COALESCE(actual_city_name, claimed_city_name) AS city_name,
        COALESCE(actual_kecamatan_name, claimed_kecamatan_name, advertised_area_raw) AS kecamatan_name,
        COALESCE(actual_kelurahan_name, claimed_kelurahan_name) AS kelurahan_name,
        CASE
            WHEN raw_point IS NULL THEN 'malformed_or_missing'
            WHEN claimed_geom IS NOT NULL AND ST_Contains(claimed_geom::geometry, raw_point::geometry) THEN 'verified_point'
            WHEN claimed_geom IS NULL AND actual_admin_id IS NOT NULL THEN 'verified_point'
            WHEN claimed_geom IS NOT NULL AND ST_DWithin(claimed_geom, raw_point, {{ var('border_buffer_meters', 750) }}) THEN 'border_buffer'
            ELSE 'district_mismatch'
        END AS location_confidence,
        CASE
            WHEN raw_point IS NOT NULL AND claimed_geom IS NOT NULL
            THEN ROUND(ST_Distance(claimed_geom, raw_point)::numeric, 1)
            ELSE NULL::numeric
        END AS distance_to_claimed_district_m
    FROM matched_claimed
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
    CASE
        WHEN location_confidence IN ('verified_point', 'border_buffer') THEN raw_point
        ELSE NULL::geography
    END AS serving_geom,
    CASE
        WHEN location_confidence IN ('verified_point', 'border_buffer') THEN parsed_lat
        ELSE NULL::double precision
    END AS serving_lat,
    CASE
        WHEN location_confidence IN ('verified_point', 'border_buffer') THEN parsed_lon
        ELSE NULL::double precision
    END AS serving_lon,
    claimed_district_centroid,
    city_name,
    kecamatan_name,
    kelurahan_name,
    distance_to_claimed_district_m
FROM classified
