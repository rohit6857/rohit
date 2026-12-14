-- Visit frequency and recency of users, with conversion by frequency band.
SELECT
  CASE WHEN sessions = 1 THEN '1 session' WHEN sessions = 2 THEN '2 sessions'
       WHEN sessions <= 4 THEN '3-4 sessions' WHEN sessions <= 9 THEN '5-9 sessions' ELSE '10+ sessions' END AS frequency,
  CASE WHEN DATE_DIFF({{ end_date|date }}, last_seen_date, DAY) <= 7 THEN 'a 0-7d'
       WHEN DATE_DIFF({{ end_date|date }}, last_seen_date, DAY) <= 30 THEN 'b 8-30d'
       WHEN DATE_DIFF({{ end_date|date }}, last_seen_date, DAY) <= 90 THEN 'c 31-90d' ELSE 'd 90d+' END AS recency,
  COUNT(*) AS users,
  COUNTIF(converted) AS converters,
  SAFE_DIVIDE(COUNTIF(converted), COUNT(*)) AS conversion_rate,
  AVG(engagement_sec) AS avg_engagement_sec
FROM {{ model('user_journeys') }}
WHERE last_seen_date BETWEEN {{ start_date|date }} AND {{ end_date|date }}
GROUP BY 1, 2
ORDER BY 1, 2
