{% import '_macros.sql' as m %}
-- Strictly ordered funnel: step k counts units that hit step k at or after
-- the time they hit step k-1. Unit = session or user (funnel scope).
WITH ev AS (
  SELECT
    {{ 'session_key' if scope == 'session' else 'user_pseudo_id' }} AS unit_key,
    event_ts, event_name, page_group, page_path
  FROM {{ model('events_flat') }}
  WHERE {{ m.window('event_date', start_date, end_date) }}
),
{% for step in steps %}
step{{ loop.index }} AS (
{% if loop.first %}
  SELECT unit_key, MIN(event_ts) AS ts, MIN(event_ts) AS first_ts
  FROM ev
  WHERE {{ step_condition(step) }}
  GROUP BY unit_key
{% else %}
  SELECT e.unit_key, MIN(e.event_ts) AS ts, ANY_VALUE(p.first_ts) AS first_ts
  FROM ev e
  JOIN step{{ loop.index - 1 }} p ON e.unit_key = p.unit_key AND e.event_ts >= p.ts
  WHERE {{ step_condition(step) }}
  {% if max_hours %}
    AND TIMESTAMP_DIFF(e.event_ts, p.first_ts, HOUR) <= {{ max_hours|int }}
  {% endif %}
  GROUP BY e.unit_key
{% endif %}
),
{% endfor %}
seg AS (
{% if scope == 'session' %}
  SELECT session_key AS unit_key, {{ dims[breakdown] if breakdown else "'All'" }} AS segment
  FROM {{ model('sessions') }}
  WHERE {{ m.window('session_date', start_date, end_date) }}
{% else %}
  SELECT user_pseudo_id AS unit_key,
         {{ {'channel': 'first_channel', 'country': 'country', 'device_category': 'device_category',
             'landing_page_group': 'first_landing_page_group'}[breakdown] if breakdown else "'All'" }} AS segment
  FROM {{ model('user_journeys') }}
{% endif %}
)
{% for step in steps %}
SELECT
  IFNULL(seg.segment, '(not set)') AS segment,
  {{ loop.index }} AS step_number,
  {{ step.name|str }} AS step_name,
  COUNT(*) AS units,
  AVG(TIMESTAMP_DIFF(s.ts, s.first_ts, SECOND)) AS avg_seconds_from_first_step
FROM step{{ loop.index }} s
LEFT JOIN seg USING (unit_key)
GROUP BY 1, 2, 3
{{ "UNION ALL" if not loop.last }}
{% endfor %}
