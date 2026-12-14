{% import '_macros.sql' as m %}
-- Form KPIs and engagement by up to three session dimensions.
SELECT
{% for d in dimensions %}
  {{ dims[d] }} AS {{ d|ident }},
{% endfor %}
{{ m.kpis() }}
FROM {{ model('sessions') }}
WHERE {{ m.window('session_date', start_date, end_date) }}
{{ m.session_filters(filters) }}
{{ m.group_by_n(dimensions|length) }}
