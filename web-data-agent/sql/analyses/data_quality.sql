{% import '_macros.sql' as m %}
-- Tracking health: unattributed traffic, missing pages, (not set) shares, by day.
SELECT
  session_date,
  COUNT(*)                                                            AS sessions,
  SAFE_DIVIDE(COUNTIF(channel = 'Direct'), COUNT(*))                  AS direct_share,
  SAFE_DIVIDE(COUNTIF(channel = {{ cfg.get('channel_grouping.default', 'Unassigned')|str }}), COUNT(*)) AS unassigned_share,
  SAFE_DIVIDE(COUNTIF(pageviews = 0), COUNT(*))                       AS no_pageview_share,
  SAFE_DIVIDE(COUNTIF(landing_page_group = {{ cfg.get('page_grouping.default', 'Other')|str }}), COUNT(*)) AS other_landing_group_share,
  SAFE_DIVIDE(COUNTIF(country = '(not set)'), COUNT(*))               AS country_not_set_share,
  SAFE_DIVIDE(COUNTIF(form_submitted AND NOT form_started), NULLIF(COUNTIF(form_submitted), 0)) AS submit_without_start_share,
  SUM(not_found_views)                                                AS not_found_views,
  COUNTIF(converted)                                                  AS converting_sessions
FROM {{ model('sessions') }}
WHERE {{ m.window('session_date', start_date, end_date) }}
GROUP BY 1
ORDER BY 1
