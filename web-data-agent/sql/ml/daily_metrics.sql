{% import '_macros.sql' as m %}
-- Daily KPI series for forecasting and anomaly detection.
SELECT
  session_date AS date,
  {% if segment_dim %}{{ dims[segment_dim] }} AS segment,{% else %}'All' AS segment,{% endif %}
{{ m.kpis() }}
FROM {{ model('sessions') }}
WHERE {{ m.window('session_date', start_date, end_date) }}
{{ m.session_filters(filters) }}
GROUP BY 1, 2
ORDER BY 1
