-- Cross-session channel journeys up to the first conversion.
SELECT
  channel_path,
  COUNT(*) AS users,
  COUNTIF(converted) AS converters,
  SAFE_DIVIDE(COUNTIF(converted), COUNT(*)) AS conversion_rate,
  AVG(sessions) AS avg_sessions
FROM {{ model('user_journeys') }}
WHERE first_seen_date BETWEEN {{ start_date|date }} AND {{ end_date|date }}
  {% if converters_only %}AND converted{% endif %}
GROUP BY 1
HAVING COUNT(*) >= {{ min_users|int }}
ORDER BY users DESC
LIMIT {{ limit|int }}
