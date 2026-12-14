{% import '_macros.sql' as m %}
-- Most common in-session paths (consecutive repeats collapsed), with conversion rate.
WITH steps AS (
  SELECT
    session_key, pv_index, session_converted, channel,
    {{ 'page_group' if level == 'page_group' else 'page_path' }} AS step
  FROM {{ model('page_views') }}
  WHERE {{ m.window('event_date', start_date, end_date) }}
  {{ m.session_filters(filters) }}
),
dedup AS (
  SELECT *, LAG(step) OVER (PARTITION BY session_key ORDER BY pv_index) AS prev_step
  FROM steps
),
collapsed AS (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY session_key ORDER BY pv_index) AS n
  FROM dedup
  WHERE prev_step IS NULL OR prev_step != step
),
paths AS (
  SELECT
    session_key,
    ANY_VALUE(session_converted) AS converted,
    STRING_AGG(step, ' > ' ORDER BY n) AS path,
    COUNT(*) AS path_length
  FROM collapsed
  WHERE n <= {{ max_steps|int }}
  GROUP BY session_key
)
SELECT
  path,
  ANY_VALUE(path_length)                     AS path_length,
  COUNT(*)                                   AS sessions,
  COUNTIF(converted)                         AS converting_sessions,
  SAFE_DIVIDE(COUNTIF(converted), COUNT(*))  AS conversion_rate
FROM paths
GROUP BY path
HAVING COUNT(*) >= {{ min_sessions|int }}
ORDER BY sessions DESC
LIMIT {{ limit|int }}
