{% import '_macros.sql' as m %}
-- Current window vs comparison window, by one dimension.
WITH base AS (
  SELECT
    {% if dimension %}{{ dims[dimension] }}{% else %}'All'{% endif %} AS segment,
    CASE WHEN session_date BETWEEN {{ start_date|date }} AND {{ end_date|date }} THEN 'current'
         ELSE 'previous' END AS period,
    *
  FROM {{ model('sessions') }}
  WHERE (session_date BETWEEN {{ start_date|date }} AND {{ end_date|date }}
         OR session_date BETWEEN {{ prev_start|date }} AND {{ prev_end|date }})
  {{ m.session_filters(filters) }}
)
SELECT segment, period,
{{ m.kpis() }}
FROM base
GROUP BY 1, 2
