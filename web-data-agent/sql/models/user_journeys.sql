-- user_journeys: one row per user (user_pseudo_id) with their cross-session
-- journey: channel path up to first conversion, time and sessions to convert.
WITH s AS (
  SELECT
    *,
    ROW_NUMBER() OVER (PARTITION BY user_pseudo_id ORDER BY session_start_ts) AS session_idx
  FROM {{ model('sessions') }}
),
first_conv AS (
  SELECT user_pseudo_id, MIN(session_idx) AS conv_session_idx, MIN(session_start_ts) AS first_conversion_ts
  FROM s
  WHERE converted
  GROUP BY user_pseudo_id
),
s2 AS (
  SELECT s.*, fc.conv_session_idx, fc.first_conversion_ts
  FROM s LEFT JOIN first_conv fc USING (user_pseudo_id)
)
SELECT
  user_pseudo_id,
  ANY_VALUE(user_id)                                                   AS user_id,
  MIN(session_date)                                                    AS first_seen_date,
  MAX(session_date)                                                    AS last_seen_date,
  COUNT(*)                                                             AS sessions,
  COUNT(DISTINCT session_date)                                         AS active_days,
  SUM(pageviews)                                                       AS pageviews,
  SUM(engagement_sec)                                                  AS engagement_sec,
  MAX(IF(session_idx = 1, channel, NULL))                              AS first_channel,
  MAX(IF(session_idx = 1, landing_page_group, NULL))                   AS first_landing_page_group,
  MAX(IF(session_idx = 1, country, NULL))                              AS country,
  MAX(IF(session_idx = 1, device_category, NULL))                      AS device_category,
  LOGICAL_OR(form_started)                                             AS form_started,
  LOGICAL_OR(form_submitted)                                           AS form_submitted,
  LOGICAL_OR(converted)                                                AS converted,
  ANY_VALUE(first_conversion_ts)                                       AS first_conversion_ts,
  ANY_VALUE(conv_session_idx)                                          AS sessions_to_convert,
  DATE_DIFF(DATE(ANY_VALUE(first_conversion_ts)), MIN(session_date), DAY) AS days_to_convert,
  MAX(IF(session_idx = conv_session_idx, channel, NULL))               AS converting_channel,
  -- path of channels up to and including the converting session (or all sessions)
  STRING_AGG(IF(conv_session_idx IS NULL OR session_idx <= conv_session_idx, channel, NULL), ' > '
             ORDER BY session_idx)                                     AS channel_path,
  STRING_AGG(IF(conv_session_idx IS NULL OR session_idx <= conv_session_idx, landing_page_group, NULL), ' > '
             ORDER BY session_idx)                                     AS landing_group_path,
  {% for c in conversions %}
  SUM(conv_{{ c.key|ident }})                                          AS conv_{{ c.key|ident }},
  SUM(conv_{{ c.key|ident }}_value)                                    AS conv_{{ c.key|ident }}_value,
  {% endfor %}
  SUM(purchase_revenue)                                                AS purchase_revenue
FROM s2
GROUP BY user_pseudo_id
