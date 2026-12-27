-- WAP Circuit Breaker 2: No Free-Text Rent
-- Enforces the core financial invariant that every active offer's rent charge
-- comes exclusively from a structured price box / hydration field, never free text.

WITH rent_claims AS (
    SELECT
        o.offer_id,
        o.source_id,
        o.rent_claim_method,
        claim_elem ->> 'claim_id' AS claim_id,
        claim_elem ->> 'field' AS claim_field,
        claim_elem ->> 'method' AS claim_method
    FROM {{ ref('fct_active_offers') }} AS o
    LEFT JOIN LATERAL jsonb_array_elements(
        COALESCE(o.offer_bundle_base -> 'claims', '[]'::jsonb)
    ) AS claim_elem
        ON (claim_elem ->> 'field') = 'rent_ordinary'
)

SELECT
    offer_id,
    source_id,
    rent_claim_method,
    claim_id,
    claim_method
FROM rent_claims
WHERE rent_claim_method IS DISTINCT FROM 'structured_price_box'
   OR claim_method IS DISTINCT FROM 'structured_price_box'
