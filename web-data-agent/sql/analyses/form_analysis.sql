{% import '_macros.sql' as m %}
-- Form starts vs submits per form (form_id or page), optionally by a session dimension.
WITH ev AS (
  SELECT e.session_key, e.user_pseudo_id, e.event_ts, e.is_form_start, e.is_form_submit, e.event_name,
         IFNULL(e.form_id, e.page_path) AS form, s.{{ breakdown_col|ident }} AS segment
  FROM {{ model('events_flat') }} e
  JOIN {{ model('sessions') }} s USING (session_key)
  WHERE {{ m.window('e.event_date', start_date, end_date) }}
    AND (e.is_form_submit OR (e.is_form_start AND e.event_name != 'page_view'))
),
per_session AS (
  SELECT form, segment, session_key, ANY_VALUE(user_pseudo_id) AS user_pseudo_id,
         MIN(IF(is_form_start, event_ts, NULL)) AS start_ts,
         MIN(IF(is_form_submit, event_ts, NULL)) AS submit_ts
  FROM ev GROUP BY 1, 2, 3
)
SELECT
  form,
  segment,
  COUNTIF(start_ts IS NOT NULL)                                       AS sessions_started,
  COUNTIF(submit_ts IS NOT NULL)                                      AS sessions_submitted,
  COUNTIF(start_ts IS NOT NULL AND submit_ts IS NOT NULL)             AS started_and_submitted,
  COUNT(DISTINCT IF(start_ts IS NOT NULL OR submit_ts IS NOT NULL, user_pseudo_id, NULL)) AS form_users,
  COUNT(DISTINCT IF(submit_ts IS NOT NULL, user_pseudo_id, NULL))     AS form_submitters,
  SAFE_DIVIDE(COUNTIF(start_ts IS NOT NULL AND submit_ts IS NOT NULL), COUNTIF(start_ts IS NOT NULL)) AS completion_rate,
  AVG(IF(submit_ts >= start_ts, TIMESTAMP_DIFF(submit_ts, start_ts, SECOND), NULL)) AS avg_seconds_to_submit
FROM per_session
GROUP BY 1, 2
HAVING COUNT(*) >= {{ min_sessions|int }}
ORDER BY sessions_started DESC
