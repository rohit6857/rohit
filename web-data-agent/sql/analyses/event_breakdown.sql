{% import '_macros.sql' as m %}
-- Any GA4 event: counts, users and sessions, optionally by a session dimension.
SELECT
  e.event_name,
  {% if breakdown %}s.{{ breakdown|ident }} AS {{ breakdown|ident }},{% endif %}
  COUNT(*) AS events,
  COUNT(DISTINCT e.user_pseudo_id) AS users,
  COUNT(DISTINCT e.session_key) AS sessions
FROM {{ model('events_flat') }} e
{% if breakdown %}JOIN {{ model('sessions') }} s USING (session_key){% endif %}
WHERE {{ m.window('e.event_date', start_date, end_date) }}
  {% if event_names %}AND e.event_name IN {{ event_names|list }}{% endif %}
GROUP BY {{ '1, 2' if breakdown else '1' }}
ORDER BY events DESC
LIMIT {{ limit|int }}
