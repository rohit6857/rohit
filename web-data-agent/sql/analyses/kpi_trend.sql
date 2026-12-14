{% import '_macros.sql' as m %}
-- KPI time series at day / week / month grain, optionally split by a dimension.
SELECT
  {{ dims[granularity] }} AS period,
  {% if dimension %}{{ dims[dimension] }} AS {{ dimension|ident }},{% endif %}
{{ m.kpis() }}
FROM {{ model('sessions') }}
WHERE {{ m.window('session_date', start_date, end_date) }}
{{ m.session_filters(filters) }}
{{ m.group_by_n(2 if dimension else 1) }}
ORDER BY 1
