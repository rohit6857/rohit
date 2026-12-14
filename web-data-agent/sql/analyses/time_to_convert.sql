-- Days and sessions from first visit to first conversion, by first-touch channel.
SELECT
  {{ 'first_channel' if by == 'first_channel' else ('country' if by == 'country' else "'All'") }} AS segment,
  CASE WHEN days_to_convert = 0 THEN '0 same day' WHEN days_to_convert <= 1 THEN '1 day'
       WHEN days_to_convert <= 7 THEN '2-7 days' WHEN days_to_convert <= 30 THEN '8-30 days'
       ELSE '31+ days' END AS days_bucket,
  CASE WHEN sessions_to_convert = 1 THEN '1' WHEN sessions_to_convert = 2 THEN '2'
       WHEN sessions_to_convert <= 4 THEN '3-4' ELSE '5+' END AS sessions_bucket,
  COUNT(*) AS converters,
  AVG(days_to_convert) AS avg_days,
  AVG(sessions_to_convert) AS avg_sessions
FROM {{ model('user_journeys') }}
WHERE converted
  AND first_seen_date BETWEEN {{ start_date|date }} AND {{ end_date|date }}
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3
