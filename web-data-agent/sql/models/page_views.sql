-- page_views: one row per page view, with everything that happened on that page
-- (engagement, scroll, form start, clicks) and the previous/next page.
WITH ev AS (
  SELECT * FROM {{ model('events_flat') }} WHERE pv_index > 0
),
per_page AS (
  SELECT
    session_key,
    pv_index,
    ANY_VALUE(user_pseudo_id)                                     AS user_pseudo_id,
    MIN(event_date)                                               AS event_date,
    MIN(IF(event_name = 'page_view', event_ts, NULL))             AS view_ts,
    MAX(event_ts)                                                 AS last_event_ts,
    ANY_VALUE(IF(event_name = 'page_view', page_path, NULL))      AS page_path,
    ANY_VALUE(IF(event_name = 'page_view', page_group, NULL))     AS page_group,
    ANY_VALUE(IF(event_name = 'page_view', page_title, NULL))     AS page_title,
    LOGICAL_OR(event_name = 'page_view' AND is_not_found)         AS is_not_found,
    SUM(IFNULL(engagement_time_msec, 0)) / 1000.0                 AS engagement_sec,
    LOGICAL_OR(event_name = 'scroll')                             AS scrolled_90,
    LOGICAL_OR(is_form_start AND event_name != 'page_view')       AS form_started_here,
    LOGICAL_OR(is_form_submit)                                    AS form_submitted_here,
    {% if primary_conversion %}
    LOGICAL_OR(is_conv_{{ primary_conversion|ident }})            AS converted_here,
    {% else %}
    LOGICAL_OR(is_form_submit)                                    AS converted_here,
    {% endif %}
    COUNTIF(event_name = 'click')                                 AS clicks,
    COUNTIF(is_custom_friction)                                   AS custom_friction_events,
    COUNTIF(event_name = {{ cfg.get('friction.site_search_event', 'view_search_results')|str }}) AS site_searches
  FROM ev
  GROUP BY session_key, pv_index
),
sequenced AS (
  SELECT
    pp.*,
    LAG(page_path)  OVER s                                        AS prev_page,
    LAG(page_group) OVER s                                        AS prev_page_group,
    LEAD(page_path) OVER s                                        AS next_page,
    LEAD(page_group) OVER s                                       AS next_page_group,
    LEAD(view_ts)   OVER s                                        AS next_view_ts,
    LAG(page_path, 2) OVER s                                      AS prev2_page,
    COUNT(*) OVER (PARTITION BY session_key)                      AS session_pageviews,
    LOGICAL_OR(converted_here) OVER w_after                         AS converted_after,
    LOGICAL_OR(form_submitted_here) OVER w_after                    AS form_submitted_after,
    LOGICAL_OR(form_started_here) OVER w_after                      AS form_started_after
  FROM per_page pp
  WINDOW s AS (PARTITION BY session_key ORDER BY pv_index),
         w_after AS (PARTITION BY session_key ORDER BY pv_index ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING)
)
SELECT
  q.session_key,
  q.user_pseudo_id,
  q.event_date,
  q.view_ts,
  q.pv_index,
  q.page_path,
  q.page_group,
  q.page_title,
  q.prev_page,
  q.prev_page_group,
  q.next_page,
  q.next_page_group,
  q.pv_index = 1                                                  AS is_entrance,
  q.next_page IS NULL                                             AS is_exit,
  TIMESTAMP_DIFF(q.next_view_ts, q.view_ts, SECOND)               AS seconds_to_next_page,
  q.engagement_sec,
  q.scrolled_90,
  q.form_started_here,
  q.form_submitted_here,
  q.converted_here,
  q.converted_after,
  q.form_started_after,
  q.form_submitted_after,
  q.clicks,
  q.site_searches,
  q.custom_friction_events,
  q.is_not_found,
  -- friction primitives
  (q.next_page IS NULL AND q.engagement_sec < {{ cfg.get('friction.quick_exit_seconds', 10) }}) AS is_quick_exit,
  (q.prev_page = q.page_path)                                     AS is_reload,
  (q.prev2_page = q.page_path AND q.prev_page != q.page_path)     AS is_pingpong,
  s.channel,
  s.source_medium,
  s.campaign,
  s.country,
  s.device_category,
  s.browser,
  s.user_type,
  s.landing_page_group,
  s.converted                                                     AS session_converted,
  s.form_started                                                  AS session_form_started,
  s.form_submitted                                                AS session_form_submitted
FROM sequenced q
LEFT JOIN {{ model('sessions') }} s USING (session_key)
