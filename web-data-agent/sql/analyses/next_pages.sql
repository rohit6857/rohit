{% import '_macros.sql' as m %}
-- Where visitors go after a page (or page group): next page / exit distribution.
SELECT
  IFNULL({{ 'next_page_group' if level == 'page_group' else 'next_page' }}, '(exit)') AS next_step,
  COUNT(*)                                                       AS views,
  COUNT(DISTINCT session_key)                                    AS sessions,
  SAFE_DIVIDE(COUNT(DISTINCT IF(converted_after, session_key, NULL)), COUNT(DISTINCT session_key)) AS conversion_rate_after
FROM {{ model('page_views') }}
WHERE {{ m.window('event_date', start_date, end_date) }}
  {% if page_group %}AND page_group = {{ page_group|str }}{% endif %}
  {% if page_path %}AND page_path = {{ page_path|str }}{% endif %}
  {{ m.session_filters(filters) }}
GROUP BY 1
ORDER BY views DESC
LIMIT {{ limit|int }}
