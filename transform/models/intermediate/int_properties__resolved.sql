{{ config(materialized='table') }}

WITH base_rooms AS (
    SELECT
        r.source_id,
        r.source_room_key,
        r.source_building_key,
        r.capture_id,
        r.canonical_url,
        r.building_title,
        r.room_variant_label,
        r.gender_policy,
        r.price_idr,
        r.house_number,
        l.serving_geom,
        l.kecamatan_name,
        -- Strip common Indonesian kost marketing stopwords for name matching
        BTRIM(REGEXP_REPLACE(
            REGEXP_REPLACE(
                LOWER(COALESCE(r.building_title, '')),
                '\y(rukita|cove|kost|kos|exclusive|eksklusif|residence|house|home|putri|putra|campur|syariah|jakarta|selatan|barat|timur|utara|pusat)\y',
                ' ',
                'g'
            ),
            '[^a-z0-9]+',
            ' ',
            'g'
        )) AS normalized_building_name,
        (r.source_id || ':' || r.source_building_key) AS building_node_key,
        (r.source_id || ':' || r.source_room_key) AS room_node_key
    FROM {{ ref('int_rooms__latest_per_source') }} AS r
    INNER JOIN {{ ref('int_locations__validated') }} AS l
        ON l.source_id = r.source_id
       AND l.source_room_key = r.source_room_key
),

tokenized AS (
    SELECT
        *,
        ARRAY(
            SELECT DISTINCT tok
            FROM UNNEST(STRING_TO_ARRAY(NULLIF(normalized_building_name, ''), ' ')) AS tok
            WHERE LENGTH(tok) >= 2
        ) AS name_tokens,
        -- "Bacang 6" and "Bacang 10" are neighbours, not one kost.
        ARRAY(
            SELECT DISTINCT num[1]
            FROM REGEXP_MATCHES(normalized_building_name, '\y([0-9]+)\y', 'g') AS num
            ORDER BY num[1]
        ) AS name_numbers
    FROM base_rooms
),

-- Candidate pairs blocked by 80m spatial radius (or identical normalized building name in same kecamatan)
-- and compatible gender policy + within 10% price proximity
candidate_pairs AS (
    SELECT
        a.room_node_key AS left_room_key,
        b.room_node_key AS right_room_key,
        a.building_node_key AS left_building_key,
        b.building_node_key AS right_building_key,
        (
            SELECT COUNT(*)::double precision
            FROM UNNEST(a.name_tokens) AS ta
            INNER JOIN UNNEST(b.name_tokens) AS tb ON ta = tb
        ) AS shared_tokens,
        (
            SELECT COUNT(DISTINCT tok)::double precision
            FROM UNNEST(a.name_tokens || b.name_tokens) AS tok
        ) AS union_tokens,
        CASE
            WHEN a.price_idr IS NOT NULL AND b.price_idr IS NOT NULL
                 AND GREATEST(a.price_idr, b.price_idr) > 0
            THEN ABS(a.price_idr - b.price_idr)::double precision / GREATEST(a.price_idr, b.price_idr)::double precision
            ELSE 0.0
        END AS price_rel_diff,
        -- Two named room types are the same room only under the same name.
        COALESCE(LOWER(BTRIM(a.room_variant_label)) = LOWER(BTRIM(b.room_variant_label)), TRUE) AS same_label
    FROM tokenized AS a
    INNER JOIN tokenized AS b
        ON a.source_id <> b.source_id
       AND a.name_numbers = b.name_numbers
       AND (
           a.gender_policy IS NULL
           OR b.gender_policy IS NULL
           OR a.gender_policy = b.gender_policy
       )
       AND (
           (a.serving_geom IS NOT NULL AND b.serving_geom IS NOT NULL
            AND ST_DWithin(a.serving_geom, b.serving_geom, {{ var('dedupe_radius_meters', 80) }}))
           OR (
               NULLIF(a.normalized_building_name, '') IS NOT NULL
               AND a.normalized_building_name = b.normalized_building_name
               AND a.normalized_building_name <> LOWER(COALESCE(a.kecamatan_name, ''))  -- "Kost Cilandak" names a district
               AND (a.serving_geom IS NULL OR b.serving_geom IS NULL)  -- two pins have already answered above
               AND LOWER(COALESCE(a.kecamatan_name, '')) = LOWER(COALESCE(b.kecamatan_name, ''))
           )
       )
),

verified_matches AS (
    SELECT
        left_room_key,
        right_room_key,
        left_building_key,
        right_building_key,
        CASE WHEN union_tokens > 0 THEN shared_tokens / union_tokens ELSE 0.0 END AS name_jaccard,
        price_rel_diff,
        same_label
    FROM candidate_pairs
    WHERE union_tokens > 0
      AND (shared_tokens / union_tokens) >= 0.50

    UNION ALL

    -- One site, one kost, several ads: the same house number at the same point or under the same name, or the same name a few doors away.
    -- Here only an equal price makes it the same room.
    SELECT
        a.room_node_key,
        b.room_node_key,
        a.building_node_key,
        b.building_node_key,
        1.0,
        CASE WHEN a.price_idr = b.price_idr THEN 0.0 ELSE 1.0 END,
        COALESCE(LOWER(BTRIM(a.room_variant_label)) = LOWER(BTRIM(b.room_variant_label)), TRUE)
    FROM tokenized AS a
    INNER JOIN tokenized AS b
        ON a.source_id = b.source_id
       AND a.building_node_key <> b.building_node_key
       AND (
           (a.house_number = b.house_number AND ST_DWithin(a.serving_geom, b.serving_geom, 5))
           OR (
               a.house_number = b.house_number AND a.kecamatan_name = b.kecamatan_name
               AND NULLIF(a.normalized_building_name, '') = b.normalized_building_name
               AND a.normalized_building_name <> LOWER(a.kecamatan_name)
           )
           OR (
               CARDINALITY(a.name_tokens) >= 2
               AND a.normalized_building_name = b.normalized_building_name
               AND a.normalized_building_name <> LOWER(COALESCE(a.kecamatan_name, ''))
               AND ST_DWithin(a.serving_geom, b.serving_geom, 300)
           )
       )
),

-- Assign deterministic canonical root key (lexicographically smallest matched building/room key)
building_clusters AS (
    SELECT
        t.room_node_key,
        LEAST(
            t.building_node_key,
            COALESCE(MIN(vm.right_building_key), t.building_node_key)
        ) AS canonical_building_root,
        COUNT(vm.right_room_key) AS match_count,
        LEAST(
            t.room_node_key,
            COALESCE(
                MIN(CASE WHEN vm.price_rel_diff <= 0.10 AND vm.same_label THEN vm.right_room_key END),
                t.room_node_key
            )
        ) AS canonical_room_root
    FROM tokenized AS t
    LEFT JOIN verified_matches AS vm
        ON vm.left_room_key = t.room_node_key
    GROUP BY t.room_node_key, t.building_node_key
)

SELECT
    t.source_id,
    t.source_room_key,
    t.source_building_key,
    t.capture_id,
    t.canonical_url,
    ('prop-' || LEFT(MD5(bc.canonical_building_root), 12))::text AS canonical_property_id,
    ('room-' || LEFT(MD5(bc.canonical_room_root), 12))::text AS canonical_room_type_id,
    CASE
        WHEN bc.match_count > 0 THEN 'confirmed'
        ELSE 'provisional'
    END AS resolution_status,
    bc.match_count::integer AS match_count
FROM tokenized AS t
INNER JOIN building_clusters AS bc
    ON bc.room_node_key = t.room_node_key
