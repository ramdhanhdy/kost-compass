-- Rent comes only from the site's own price field, never from the ad's free text.
SELECT
    o.offer_id,
    o.ordinary_rent_idr,
    r.price_idr
FROM {{ ref('fct_active_offers') }} AS o
LEFT JOIN {{ ref('int_rooms__latest_per_source') }} AS r
    ON r.source_id = o.source_id
   AND r.source_room_key = o.source_room_key
WHERE o.rent_claim_method IS DISTINCT FROM 'structured_price_box'
   OR o.ordinary_rent_idr IS DISTINCT FROM r.price_idr
