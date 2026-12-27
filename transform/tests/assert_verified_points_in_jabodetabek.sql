-- WAP Circuit Breaker 4: Verified Points Inside Jabodetabek Service Area Envelope
-- Guarantees map search never serves stray overseas or out-of-island pins.

SELECT
    offer_id,
    source_id,
    location_confidence,
    lat,
    lon,
    kecamatan_name
FROM {{ ref('fct_active_offers') }}
WHERE location_confidence IN ('verified_point', 'border_buffer', 'street_point')
  AND (
      serving_geom IS NULL
      OR lat IS NULL
      OR lon IS NULL
      OR lat NOT BETWEEN -6.80 AND -5.90
      OR lon NOT BETWEEN 106.35 AND 107.30
  )
