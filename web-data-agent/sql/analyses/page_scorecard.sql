{% import '_macros.sql' as m %}
-- Page (or page group) scorecard from the page_views model.
WITH pv AS (
  SELECT * FROM {{ model('page_views') }}
  WHERE {{ m.window('event_date', start_date, end_date) }}
  {% if page_group %}AND page_group = {{ page_group|str }}{% endif %}
  {% if page_regex %}AND REGEXP_CONTAINS(page_path, {{ page_regex|regex }}){% endif %}
  {{ m.session_filters(filters) }}
)
SELECT
  {{ 'page_group' if level == 'page_group' else 'page_path' }}           AS page,
  {% if level != 'page_group' %}ANY_VALUE(page_group) AS page_group,{% endif %}
  COUNT(*)                                                               AS views,
  COUNT(DISTINCT session_key)                                            AS sessions,
  COUNT(DISTINCT user_pseudo_id)                                         AS users,
  COUNTIF(is_entrance)                                                   AS entrances,
  COUNTIF(is_exit)                                                       AS exits,
  SAFE_DIVIDE(COUNTIF(is_exit), COUNT(*))                                AS exit_rate,
  SAFE_DIVIDE(COUNTIF(is_entrance AND is_exit), COUNTIF(is_entrance))    AS single_page_entrance_rate,
  AVG(engagement_sec)                                                    AS avg_engagement_sec,
  SAFE_DIVIDE(COUNTIF(scrolled_90), COUNT(*))                            AS scroll_90_rate,
  SAFE_DIVIDE(COUNTIF(is_quick_exit), NULLIF(COUNTIF(is_exit), 0))       AS quick_exit_share_of_exits,
  COUNT(DISTINCT IF(form_started_after, session_key, NULL))              AS sessions_form_start_after,
  COUNT(DISTINCT IF(form_submitted_after, session_key, NULL))            AS sessions_form_submit_after,
  COUNT(DISTINCT IF(converted_after, session_key, NULL))                 AS sessions_converted_after,
  SAFE_DIVIDE(COUNT(DISTINCT IF(converted_after, session_key, NULL)),
              COUNT(DISTINCT session_key))                               AS conversion_rate_after_view,
  COUNTIF(is_not_found)                                                  AS not_found_views,
  COUNTIF(is_reload)                                                     AS reloads,
  COUNTIF(is_pingpong)                                                   AS pingpongs,
  SUM(site_searches)                                                     AS site_searches,
  SUM(custom_friction_events)                                            AS custom_friction_events
FROM pv
GROUP BY 1{% if level != 'page_group' %}{% endif %}

HAVING COUNT(*) >= {{ min_views|int }}
ORDER BY views DESC
LIMIT {{ limit|int }}
