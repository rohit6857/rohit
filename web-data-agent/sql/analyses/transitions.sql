{% import '_macros.sql' as m %}
-- Page-group transition matrix (from -> to), the base for journey maps / Sankey charts.
SELECT
  IFNULL(prev_page_group, '(entrance)') AS from_group,
  page_group                             AS to_group,
  COUNT(*)                               AS transitions,
  COUNT(DISTINCT session_key)            AS sessions
FROM {{ model('page_views') }}
WHERE {{ m.window('event_date', start_date, end_date) }}
{{ m.session_filters(filters) }}
GROUP BY 1, 2
UNION ALL
SELECT page_group, '(exit)', COUNT(*), COUNT(DISTINCT session_key)
FROM {{ model('page_views') }}
WHERE {{ m.window('event_date', start_date, end_date) }} AND is_exit
{{ m.session_filters(filters) }}
GROUP BY 1, 2
