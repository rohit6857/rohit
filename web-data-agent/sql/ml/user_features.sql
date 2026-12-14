-- User-level features observed in [cutoff - feature_window_days, cutoff) and,
-- when with_label is true, outcomes in [cutoff, cutoff + label_window_days).
-- Used by every Python model (propensity, return likelihood, segmentation).
WITH obs AS (
  SELECT * FROM {{ model('sessions') }}
  WHERE session_date >= DATE_SUB({{ cutoff|date }}, INTERVAL {{ feature_days|int }} DAY)
    AND session_date < {{ cutoff|date }}
),
ranked AS (
  SELECT *,
         ROW_NUMBER() OVER (PARTITION BY user_pseudo_id ORDER BY session_start_ts) AS first_rank,
         ROW_NUMBER() OVER (PARTITION BY user_pseudo_id ORDER BY session_start_ts DESC) AS last_rank
  FROM obs
),
feat AS (
  SELECT
    user_pseudo_id,
    COUNT(*)                                                   AS sessions,
    COUNT(DISTINCT session_date)                               AS active_days,
    SUM(pageviews)                                             AS pageviews,
    SUM(unique_pages)                                          AS unique_pages,
    SUM(engagement_sec)                                        AS engagement_sec,
    AVG(engagement_sec)                                        AS avg_engagement_sec,
    AVG(pageviews)                                             AS avg_pageviews,
    AVG(CAST(is_engaged AS INT64))                             AS engaged_share,
    AVG(CAST(scrolled_90 AS INT64))                            AS scroll_share,
    DATE_DIFF({{ cutoff|date }}, MAX(session_date), DAY)       AS recency_days,
    DATE_DIFF({{ cutoff|date }}, MIN(session_date), DAY)       AS tenure_days,
    COUNT(DISTINCT channel)                                    AS n_channels,
    COUNTIF(viewed_home)                                       AS sessions_home,
    COUNTIF(viewed_service)                                    AS sessions_service,
    COUNTIF(viewed_pricing)                                    AS sessions_pricing,
    COUNTIF(viewed_form_page)                                  AS sessions_form_page,
    COUNTIF(form_started)                                      AS sessions_form_started,
    COUNTIF(form_submitted)                                    AS sessions_form_submitted,
    COUNTIF(converted)                                         AS sessions_converted,
    SUM(site_searches)                                         AS site_searches,
    SUM(not_found_views)                                       AS not_found_views,
    SUM(outbound_clicks)                                       AS outbound_clicks,
    SUM(file_downloads)                                        AS file_downloads,
    COUNTIF(channel IN ('Paid Search', 'Paid Social', 'Display', 'Paid Other')) AS paid_sessions,
    MAX(IF(first_rank = 1, channel, NULL))                     AS first_channel,
    MAX(IF(last_rank = 1, channel, NULL))                      AS last_channel,
    MAX(IF(last_rank = 1, landing_page_group, NULL))           AS last_landing_group,
    MAX(IF(last_rank = 1, country, NULL))                      AS country,
    MAX(IF(last_rank = 1, device_category, NULL))              AS device_category,
    MAX(IF(last_rank = 1, browser, NULL))                      AS browser,
    MAX(IF(last_rank = 1, CAST(is_engaged AS INT64), NULL))    AS last_session_engaged,
    MAX(IF(last_rank = 1, hour_of_day, NULL))                  AS last_hour_of_day
  FROM ranked
  GROUP BY user_pseudo_id
){% if with_label %},
outcome AS (
  SELECT
    user_pseudo_id,
    LOGICAL_OR(converted)  AS label_converted,
    COUNT(*) > 0           AS label_returned,
    LOGICAL_OR(form_submitted) AS label_form_submitted
  FROM {{ model('sessions') }}
  WHERE session_date >= {{ cutoff|date }}
    AND session_date < DATE_ADD({{ cutoff|date }}, INTERVAL {{ label_days|int }} DAY)
  GROUP BY user_pseudo_id
){% endif %}

SELECT
  f.*{% if with_label %},
  IFNULL(o.label_converted, FALSE)      AS label_converted,
  IFNULL(o.label_returned, FALSE)       AS label_returned,
  IFNULL(o.label_form_submitted, FALSE) AS label_form_submitted{% endif %}

FROM feat f
{% if with_label %}LEFT JOIN outcome o USING (user_pseudo_id){% endif %}
