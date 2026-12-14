-- sessions: one row per session with source, channel, landing/exit page,
-- engagement, form KPIs, conversions and friction counters.
WITH ev AS (
  SELECT * FROM {{ model('events_flat') }}
),
firsts AS (
  -- first non-null value inside the session, by event order
  SELECT DISTINCT
    session_key,
    FIRST_VALUE(ev_source IGNORE NULLS) OVER w        AS first_source,
    FIRST_VALUE(ev_medium IGNORE NULLS) OVER w        AS first_medium,
    FIRST_VALUE(ev_campaign IGNORE NULLS) OVER w      AS first_campaign,
    FIRST_VALUE(referrer_host IGNORE NULLS) OVER w    AS first_referrer_host,
    FIRST_VALUE(device_category IGNORE NULLS) OVER w  AS device_category,
    FIRST_VALUE(operating_system IGNORE NULLS) OVER w AS operating_system,
    FIRST_VALUE(browser IGNORE NULLS) OVER w          AS browser,
    FIRST_VALUE(language IGNORE NULLS) OVER w         AS language,
    FIRST_VALUE(country IGNORE NULLS) OVER w          AS country,
    FIRST_VALUE(region IGNORE NULLS) OVER w           AS region,
    FIRST_VALUE(city IGNORE NULLS) OVER w             AS city,
    FIRST_VALUE(user_id IGNORE NULLS) OVER w          AS user_id
  FROM ev
  WINDOW w AS (PARTITION BY session_key ORDER BY event_seq
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
),
pages AS (
  SELECT DISTINCT
    session_key,
    FIRST_VALUE(page_path) OVER p  AS landing_page,
    FIRST_VALUE(page_group) OVER p AS landing_page_group,
    LAST_VALUE(page_path) OVER p   AS exit_page,
    LAST_VALUE(page_group) OVER p  AS exit_page_group
  FROM ev
  WHERE event_name = 'page_view'
  WINDOW p AS (PARTITION BY session_key ORDER BY event_seq
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
),
agg AS (
  SELECT
    session_key,
    ANY_VALUE(user_pseudo_id)                                     AS user_pseudo_id,
    MIN(event_date)                                               AS session_date,
    MIN(event_ts)                                                 AS session_start_ts,
    MAX(event_ts)                                                 AS session_end_ts,
    MAX(ga_session_number)                                        AS ga_session_number,
    LOGICAL_OR(ev_gclid)                                          AS gclid_present,
    COUNT(*)                                                      AS events,
    COUNTIF(event_name = 'page_view')                             AS pageviews,
    COUNT(DISTINCT IF(event_name = 'page_view', page_path, NULL)) AS unique_pages,
    SUM(IFNULL(engagement_time_msec, 0)) / 1000.0                 AS engagement_sec,
    LOGICAL_OR(session_engaged = '1')                             AS ga_engaged_flag,
    LOGICAL_OR(event_name = 'scroll')                             AS scrolled_90,
    LOGICAL_OR(event_name = 'first_visit')                        AS is_first_visit,
    -- form KPIs
    LOGICAL_OR(is_form_start)                                     AS form_started,
    LOGICAL_OR(is_form_submit)                                    AS form_submitted,
    COUNTIF(is_form_start AND event_name != 'page_view')          AS form_start_events,
    COUNTIF(is_form_submit)                                       AS form_submit_events,
    -- conversions
    {% for c in conversions %}
    COUNTIF(is_conv_{{ c.key|ident }})                            AS conv_{{ c.key|ident }},
    SUM(IFNULL(conv_value_{{ c.key|ident }}, 0))                  AS conv_{{ c.key|ident }}_value,
    {% endfor %}
    SUM(IFNULL(purchase_revenue, 0))                              AS purchase_revenue,
    -- page-group touches
    LOGICAL_OR(event_name = 'page_view' AND page_group = 'Home')    AS viewed_home,
    LOGICAL_OR(event_name = 'page_view' AND page_group = 'Service') AS viewed_service,
    LOGICAL_OR(event_name = 'page_view' AND page_group = 'Pricing') AS viewed_pricing,
    LOGICAL_OR(event_name = 'page_view' AND page_group = 'Form')    AS viewed_form_page,
    STRING_AGG(DISTINCT IF(event_name = 'page_view', page_group, NULL), '|') AS page_groups_viewed,
    -- friction counters
    COUNTIF(event_name = 'page_view' AND is_not_found)            AS not_found_views,
    COUNTIF(is_custom_friction)                                   AS custom_friction_events,
    COUNTIF(event_name = {{ cfg.get('friction.site_search_event', 'view_search_results')|str }}) AS site_searches,
    COUNTIF(event_name = 'click' AND outbound = 'true')           AS outbound_clicks,
    COUNTIF(event_name = 'file_download')                         AS file_downloads
  FROM ev
  GROUP BY session_key
),
joined AS (
  SELECT
    a.*,
    f.* EXCEPT (session_key),
    p.landing_page, p.landing_page_group, p.exit_page, p.exit_page_group
  FROM agg a
  LEFT JOIN firsts f USING (session_key)
  LEFT JOIN pages p USING (session_key)
),
sourced AS (
  SELECT
    j.*,
    -- GA4 conventions: no source = (direct)/(none); gclid without utm = google/cpc;
    -- a referrer with no utm = <host>/referral
    LOWER(CASE
      WHEN first_source IS NOT NULL THEN first_source
      WHEN gclid_present THEN 'google'
      WHEN first_referrer_host IS NOT NULL THEN first_referrer_host
      ELSE '(direct)' END)                                         AS src,
    LOWER(CASE
      WHEN first_medium IS NOT NULL THEN first_medium
      WHEN first_source IS NOT NULL THEN '(not set)'
      WHEN gclid_present THEN 'cpc'
      WHEN first_referrer_host IS NOT NULL THEN 'referral'
      ELSE '(none)' END)                                           AS med,
    LOWER(IFNULL(first_campaign, '(not set)'))                     AS cmp,
    first_referrer_host                                            AS referrer_host
  FROM joined j
)
SELECT
  session_key,
  user_pseudo_id,
  user_id,
  session_date,
  session_start_ts,
  session_end_ts,
  TIMESTAMP_DIFF(session_end_ts, session_start_ts, SECOND)          AS duration_sec,
  ga_session_number,
  IF(IFNULL(ga_session_number, 1) = 1 OR is_first_visit, 'new', 'returning') AS user_type,
  src                                                               AS source,
  med                                                               AS medium,
  cmp                                                               AS campaign,
  CONCAT(src, ' / ', med)                                           AS source_medium,
  referrer_host,
  gclid_present,
  {{ channel_case() }}                                              AS channel,
  IFNULL(device_category, '(not set)')                              AS device_category,
  IFNULL(operating_system, '(not set)')                             AS operating_system,
  IFNULL(browser, '(not set)')                                      AS browser,
  IFNULL(language, '(not set)')                                     AS language,
  IFNULL(country, '(not set)')                                      AS country,
  IFNULL(region, '(not set)')                                       AS region,
  IFNULL(city, '(not set)')                                         AS city,
  IFNULL(landing_page, '(not set)')                                 AS landing_page,
  IFNULL(landing_page_group, '(not set)')                           AS landing_page_group,
  IFNULL(exit_page, '(not set)')                                    AS exit_page,
  IFNULL(exit_page_group, '(not set)')                              AS exit_page_group,
  events,
  pageviews,
  unique_pages,
  engagement_sec,
  -- GA4 engaged session: flag set, or >=10s engaged, or >=2 page views, or a conversion
  (ga_engaged_flag OR engagement_sec >= 10 OR pageviews >= 2
   {% for c in conversions %} OR conv_{{ c.key|ident }} > 0{% endfor %})  AS is_engaged,
  scrolled_90,
  form_started,
  form_submitted,
  form_start_events,
  form_submit_events,
  {% for c in conversions %}
  conv_{{ c.key|ident }},
  conv_{{ c.key|ident }}_value,
  {% endfor %}
  {% if primary_conversion %}
  conv_{{ primary_conversion|ident }} > 0                           AS converted,
  {% else %}
  form_submitted                                                    AS converted,
  {% endif %}
  purchase_revenue,
  viewed_home,
  viewed_service,
  viewed_pricing,
  viewed_form_page,
  page_groups_viewed,
  not_found_views,
  custom_friction_events,
  site_searches,
  outbound_clicks,
  file_downloads,
  EXTRACT(DAYOFWEEK FROM session_start_ts)                          AS day_of_week,
  EXTRACT(HOUR FROM session_start_ts)                               AS hour_of_day
FROM sourced
