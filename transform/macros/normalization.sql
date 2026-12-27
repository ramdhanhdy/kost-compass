{% macro parse_lat_in_indonesia(raw_expr) -%}
CASE
    WHEN NULLIF(BTRIM(({{ raw_expr }})::text), '') ~ '^-?[0-9]+(\.[0-9]+)?$'
     AND (NULLIF(BTRIM(({{ raw_expr }})::text), ''))::double precision BETWEEN -11.5 AND 6.5
    THEN (NULLIF(BTRIM(({{ raw_expr }})::text), ''))::double precision
    ELSE NULL::double precision
END
{%- endmacro %}

{% macro parse_lon_in_indonesia(raw_expr) -%}
CASE
    WHEN NULLIF(BTRIM(({{ raw_expr }})::text), '') ~ '^-?[0-9]+(\.[0-9]+)?$'
     AND (NULLIF(BTRIM(({{ raw_expr }})::text), ''))::double precision BETWEEN 94.0 AND 141.5
    THEN (NULLIF(BTRIM(({{ raw_expr }})::text), ''))::double precision
    ELSE NULL::double precision
END
{%- endmacro %}

{% macro parse_idr_amount(raw_expr) -%}
CASE
    WHEN NULLIF(BTRIM(({{ raw_expr }})::text), '') IS NULL THEN NULL::bigint
    WHEN LOWER(({{ raw_expr }})::text) ~ '[0-9]+([.,][0-9]+)?\s*(juta|jt)\b' THEN
        CASE
            WHEN ROUND(
                REPLACE(
                    (REGEXP_MATCH(LOWER(({{ raw_expr }})::text), '([0-9]+(?:[.,][0-9]+)?)\s*(?:juta|jt)\b'))[1],
                    ',', '.'
                )::numeric * 1000000
            )::bigint >= {{ var('min_valid_rent_idr', 100000) }}
            THEN ROUND(
                REPLACE(
                    (REGEXP_MATCH(LOWER(({{ raw_expr }})::text), '([0-9]+(?:[.,][0-9]+)?)\s*(?:juta|jt)\b'))[1],
                    ',', '.'
                )::numeric * 1000000
            )::bigint
            ELSE NULL::bigint
        END
    WHEN LOWER(({{ raw_expr }})::text) ~ '[0-9]+([.,][0-9]+)?\s*(ribu|rb|k)\b' THEN
        CASE
            WHEN ROUND(
                REPLACE(
                    (REGEXP_MATCH(LOWER(({{ raw_expr }})::text), '([0-9]+(?:[.,][0-9]+)?)\s*(?:ribu|rb|k)\b'))[1],
                    ',', '.'
                )::numeric * 1000
            )::bigint >= {{ var('min_valid_rent_idr', 100000) }}
            THEN ROUND(
                REPLACE(
                    (REGEXP_MATCH(LOWER(({{ raw_expr }})::text), '([0-9]+(?:[.,][0-9]+)?)\s*(?:ribu|rb|k)\b'))[1],
                    ',', '.'
                )::numeric * 1000
            )::bigint
            ELSE NULL::bigint
        END
    WHEN REGEXP_REPLACE(({{ raw_expr }})::text, '[^0-9]', '', 'g') ~ '^[0-9]{6,10}$'
     AND (REGEXP_REPLACE(({{ raw_expr }})::text, '[^0-9]', '', 'g'))::bigint >= {{ var('min_valid_rent_idr', 100000) }}
    THEN (REGEXP_REPLACE(({{ raw_expr }})::text, '[^0-9]', '', 'g'))::bigint
    ELSE NULL::bigint
END
{%- endmacro %}

{% macro normalize_gender_policy(raw_expr) -%}
CASE
    WHEN LOWER(COALESCE(({{ raw_expr }})::text, '')) ~ '(putri|wanita|perempuan|female|cewek)' THEN 'putri'::text
    WHEN LOWER(COALESCE(({{ raw_expr }})::text, '')) ~ '(putra|pria|laki|male|cowok)' THEN 'putra'::text
    WHEN LOWER(COALESCE(({{ raw_expr }})::text, '')) ~ '(campur|mixed|both)' THEN 'campur'::text
    ELSE NULL::text
END
{%- endmacro %}

{% macro compute_text_sha256(text_expr) -%}
('sha256:' || ENCODE(SHA256(CONVERT_TO(COALESCE(({{ text_expr }})::text, ''), 'UTF8')), 'hex'))::text
{%- endmacro %}

{% macro normalize_availability(raw_expr, available_count_expr='NULL') -%}
CASE
    WHEN ({{ available_count_expr }}) IS NOT NULL AND ({{ available_count_expr }})::text ~ '^[0-9]+$' THEN
        CASE WHEN ({{ available_count_expr }})::integer > 0 THEN 'available'::text ELSE 'full'::text END
    WHEN LOWER(COALESCE(({{ raw_expr }})::text, '')) ~ '(penuh|full|habis|sold|unavailable|not_available)' THEN 'full'::text
    WHEN LOWER(COALESCE(({{ raw_expr }})::text, '')) ~ '(tersedia|available|kosong|sisa)' THEN 'available'::text
    ELSE 'unknown'::text
END
{%- endmacro %}
