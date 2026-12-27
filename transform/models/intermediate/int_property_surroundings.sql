{{ config(materialized='table') }}

WITH validated_points AS (
    SELECT
        source_id,
        source_room_key,
        serving_geom,
        serving_lat,
        serving_lon,
        location_confidence
    FROM {{ ref('int_locations__validated') }}
),

unique_geoms AS (
    SELECT DISTINCT
        serving_geom,
        serving_lat,
        serving_lon
    FROM validated_points
    WHERE serving_geom IS NOT NULL
      AND location_confidence IN ('verified_point', 'border_buffer')
),

transit AS (
    SELECT
        stop_id,
        network,
        line_name,
        stop_name,
        geom
    FROM {{ source('raw', 'transit_stops') }}
),

pois AS (
    SELECT
        poi_id,
        amenity_category,
        display_name,
        brand,
        geom
    FROM {{ source('raw', 'osm_pois') }}
),

geom_metrics AS (
    SELECT
        g.serving_geom,
        -- Deterministic ~150m spatial cell key compatible with cache.hex_routes without extra C extensions
        ('cell9:' || TO_CHAR(ROUND(g.serving_lat::numeric, 3), 'FM990.000') || ':' || TO_CHAR(ROUND(g.serving_lon::numeric, 3), 'FM990.000'))::text AS h3_res9_index,

        rail.stop_id AS nearest_rail_stop_id,
        rail.stop_name AS nearest_rail_stop_name,
        rail.network AS nearest_rail_network,
        rail.distance_m AS nearest_rail_distance_m,

        brt.stop_name AS nearest_brt_stop_name,
        brt.distance_m AS nearest_brt_distance_m,

        minimarket.distance_m AS nearest_minimarket_m,
        supermarket.distance_m AS nearest_supermarket_m,

        gym.distance_m AS nearest_gym_m,
        gym.display_name AS nearest_gym_name,

        mall.distance_m AS nearest_mall_m,
        mall.display_name AS nearest_mall_name,

        laundry.distance_m AS nearest_laundry_m,
        healthcare.distance_m AS nearest_healthcare_m,
        COALESCE(food.cnt, 0)::integer AS food_places_within_300m
    FROM unique_geoms AS g
    LEFT JOIN LATERAL (
        SELECT
            t.stop_id,
            t.stop_name,
            t.network,
            ROUND(ST_Distance(g.serving_geom, t.geom))::integer AS distance_m
        FROM transit AS t
        WHERE t.network IN ('mrt', 'lrt', 'krl')
        ORDER BY g.serving_geom <-> t.geom
        LIMIT 1
    ) AS rail ON TRUE
    LEFT JOIN LATERAL (
        SELECT
            t.stop_name,
            ROUND(ST_Distance(g.serving_geom, t.geom))::integer AS distance_m
        FROM transit AS t
        WHERE t.network = 'transjakarta_brt'
        ORDER BY g.serving_geom <-> t.geom
        LIMIT 1
    ) AS brt ON TRUE
    LEFT JOIN LATERAL (
        SELECT ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'minimarket'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS minimarket ON TRUE
    LEFT JOIN LATERAL (
        SELECT ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'supermarket'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS supermarket ON TRUE
    LEFT JOIN LATERAL (
        SELECT
            COALESCE(p.display_name, p.brand) AS display_name,
            ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'gym'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS gym ON TRUE
    LEFT JOIN LATERAL (
        SELECT
            COALESCE(p.display_name, p.brand) AS display_name,
            ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'mall'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS mall ON TRUE
    LEFT JOIN LATERAL (
        SELECT ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'laundry'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS laundry ON TRUE
    LEFT JOIN LATERAL (
        SELECT ROUND(ST_Distance(g.serving_geom, p.geom))::integer AS distance_m
        FROM pois AS p
        WHERE p.amenity_category = 'healthcare'
        ORDER BY g.serving_geom <-> p.geom
        LIMIT 1
    ) AS healthcare ON TRUE
    LEFT JOIN LATERAL (
        SELECT COUNT(*) AS cnt
        FROM pois AS p
        WHERE p.amenity_category = 'food_court_warung'
          AND ST_DWithin(g.serving_geom, p.geom, {{ var('food_radius_meters', 300) }})
    ) AS food ON TRUE
)

SELECT
    vp.source_id,
    vp.source_room_key,
    gm.h3_res9_index,
    gm.nearest_rail_stop_id,
    gm.nearest_rail_stop_name,
    gm.nearest_rail_network,
    gm.nearest_rail_distance_m,
    gm.nearest_brt_stop_name,
    gm.nearest_brt_distance_m,
    gm.nearest_minimarket_m,
    gm.nearest_supermarket_m,
    gm.nearest_gym_m,
    gm.nearest_gym_name,
    gm.nearest_mall_m,
    gm.nearest_mall_name,
    gm.nearest_laundry_m,
    gm.nearest_healthcare_m,
    COALESCE(gm.food_places_within_300m, 0)::integer AS food_places_within_300m
FROM validated_points AS vp
LEFT JOIN geom_metrics AS gm
    ON vp.serving_geom = gm.serving_geom
