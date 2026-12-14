{% import '_macros.sql' as m %}
-- Site search terms: volume, exits after search, conversion after search.
WITH s AS (
  SELECT e.session_key, LOWER(TRIM(e.search_term)) AS term, e.page_path, e.pv_index,
         pv.is_exit, pv.converted_after
  FROM {{ model('events_flat') }} e
  LEFT JOIN {{ model('page_views') }} pv ON pv.session_key = e.session_key AND pv.pv_index = e.pv_index
  WHERE {{ m.window('e.event_date', start_date, end_date) }}
    AND e.event_name = {{ cfg.get('friction.site_search_event', 'view_search_results')|str }}
)
SELECT
  IFNULL(term, '(not set)') AS search_term,
  COUNT(*) AS searches,
  COUNT(DISTINCT session_key) AS sessions,
  SAFE_DIVIDE(COUNTIF(is_exit), COUNT(*)) AS search_exit_rate,
  SAFE_DIVIDE(COUNT(DISTINCT IF(converted_after, session_key, NULL)), COUNT(DISTINCT session_key)) AS conversion_rate_after
FROM s
GROUP BY 1
ORDER BY searches DESC
LIMIT {{ limit|int }}
