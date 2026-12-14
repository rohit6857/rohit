-- All channel paths (to first conversion) with counts, for attribution models.
SELECT
  channel_path,
  COUNT(*) AS users,
  COUNTIF(converted) AS conversions,
  SUM(IF(converted, conv_{{ (primary_conversion or conversions[0].key)|ident }}_value, 0)) AS conversion_value
FROM {{ model('user_journeys') }}
WHERE first_seen_date BETWEEN {{ start_date|date }} AND {{ end_date|date }}
  AND channel_path IS NOT NULL
GROUP BY 1
