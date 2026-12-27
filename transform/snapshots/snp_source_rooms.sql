{% snapshot snp_source_rooms %}
{{
    config(
      target_schema='snapshots',
      unique_key="source_id || ':' || source_room_key",
      strategy='check',
      check_cols=[
          'price_idr',
          'promo_price_idr',
          'billing_period',
          'structured_min_months',
          'structured_availability',
          'text_sha256'
      ],
      invalidate_hard_deletes=True
    )
}}

SELECT *
FROM {{ ref('int_rooms__latest_per_source') }}

{% endsnapshot %}
