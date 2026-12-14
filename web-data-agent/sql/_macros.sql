{# ---------------------------------------------------------------------------
   Shared macros. BigQuery is the production engine; the duckdb branches exist
   only so the full pipeline can be tested locally on synthetic GA4 data.
--------------------------------------------------------------------------- #}

{% macro param_str(key) -%}
{% if engine == 'duckdb' -%}
COALESCE(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.string_value,
         CAST(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.int_value AS VARCHAR))
{%- else -%}
(SELECT COALESCE(value.string_value, CAST(value.int_value AS STRING), CAST(value.double_value AS STRING))
   FROM UNNEST(event_params) WHERE key = {{ key|str }} LIMIT 1)
{%- endif %}
{%- endmacro %}

{% macro param_int(key) -%}
{% if engine == 'duckdb' -%}
COALESCE(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.int_value,
         TRY_CAST(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.string_value AS BIGINT))
{%- else -%}
(SELECT COALESCE(value.int_value, CAST(value.double_value AS INT64), SAFE_CAST(value.string_value AS INT64))
   FROM UNNEST(event_params) WHERE key = {{ key|str }} LIMIT 1)
{%- endif %}
{%- endmacro %}

{% macro param_num(key) -%}
{% if engine == 'duckdb' -%}
COALESCE(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.double_value,
         CAST(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.int_value AS DOUBLE),
         TRY_CAST(list_extract(list_filter(event_params, x -> x.key = {{ key|str }}), 1).value.string_value AS DOUBLE))
{%- else -%}
(SELECT COALESCE(value.double_value, CAST(value.int_value AS FLOAT64), value.float_value, SAFE_CAST(value.string_value AS FLOAT64))
   FROM UNNEST(event_params) WHERE key = {{ key|str }} LIMIT 1)
{%- endif %}
{%- endmacro %}

{# GA4 export source, restricted to the date window by table suffix (cheap). #}
{% macro source_events(start_date, end_date) -%}
{% if engine == 'duckdb' -%}
ga4_events WHERE _TABLE_SUFFIX BETWEEN {{ start_date.strftime('%Y%m%d')|str }} AND {{ end_date.strftime('%Y%m%d')|str }}
{%- else -%}
{{ cfg.source_wildcard() }}
WHERE (_TABLE_SUFFIX BETWEEN {{ start_date.strftime('%Y%m%d')|str }} AND {{ end_date.strftime('%Y%m%d')|str }}
{% if cfg.get('bigquery.include_intraday') %}
       OR _TABLE_SUFFIX BETWEEN {{ ('intraday_' ~ start_date.strftime('%Y%m%d'))|str }} AND {{ ('intraday_' ~ end_date.strftime('%Y%m%d'))|str }}
{% endif %}
      )
{%- endif %}
{%- endmacro %}

{% macro parse_event_date(col) -%}
{% if engine == 'duckdb' -%}
CAST(strptime({{ col }}, '%Y%m%d') AS DATE)
{%- else -%}
PARSE_DATE('%Y%m%d', {{ col }})
{%- endif %}
{%- endmacro %}

{# Path part of a URL: no scheme, host, query string or fragment; lower case. #}
{% macro url_path(col) -%}
LOWER(REGEXP_EXTRACT({{ col }}, r'^(?:[a-zA-Z]+://[^/?#]+)?([^?#]*)'))
{%- endmacro %}

{% macro url_host(col) -%}
LOWER(REGEXP_EXTRACT({{ col }}, r'^(?:[a-zA-Z]+://)?([^/?#:]+)'))
{%- endmacro %}

{# Standard date window filter on a modelled table. #}
{% macro window(col, start_date, end_date) -%}
{{ col }} BETWEEN {{ start_date|date }} AND {{ end_date|date }}
{%- endmacro %}

{# Optional equality filters passed as {column: value}. Columns are whitelisted by the caller. #}
{% macro filters_sql(filters) -%}
{% for col, val in (filters or {}).items() %}
  AND {{ col|ident }} = {{ val|str }}
{% endfor %}
{%- endmacro %}

{# Core KPI block on the sessions model. Rohit's form KPIs are first-class:
   traffic, form users, web to form %, form submit rate, submit rate.
   unit = forms.traffic_unit ("users" counts distinct users, "sessions" counts sessions). #}
{% macro kpis(unit=None) -%}
{% set unit = unit or cfg.get('forms.traffic_unit', 'users') %}
{% if unit == 'sessions' %}
  {% set traffic = 'COUNT(*)' %}
  {% set form_users = 'COUNTIF(form_started OR form_submitted)' %}
  {% set form_submitters = 'COUNTIF(form_submitted)' %}
{% else %}
  {% set traffic = 'COUNT(DISTINCT user_pseudo_id)' %}
  {% set form_users = 'COUNT(DISTINCT IF(form_started OR form_submitted, user_pseudo_id, NULL))' %}
  {% set form_submitters = 'COUNT(DISTINCT IF(form_submitted, user_pseudo_id, NULL))' %}
{% endif %}
  {{ traffic }}                                                    AS traffic,
  {{ form_users }}                                                 AS form_users,
  {{ form_submitters }}                                            AS form_submitters,
  SAFE_DIVIDE({{ form_users }}, {{ traffic }})                     AS web_to_form_pct,
  SAFE_DIVIDE({{ form_submitters }}, {{ form_users }})             AS form_submit_rate,
  SAFE_DIVIDE({{ form_submitters }}, {{ traffic }})                AS submit_rate,
  COUNT(DISTINCT user_pseudo_id)                                   AS users,
  COUNT(DISTINCT IF(user_type = 'new', user_pseudo_id, NULL))      AS new_users,
  COUNT(*)                                                         AS sessions,
  COUNTIF(is_engaged)                                              AS engaged_sessions,
  SAFE_DIVIDE(COUNTIF(is_engaged), COUNT(*))                       AS engagement_rate,
  1 - SAFE_DIVIDE(COUNTIF(is_engaged), COUNT(*))                   AS bounce_rate,
  SAFE_DIVIDE(SUM(engagement_sec), COUNT(*))                       AS avg_engagement_sec,
  SAFE_DIVIDE(SUM(pageviews), COUNT(*))                            AS pages_per_session,
  COUNTIF(converted)                                               AS converting_sessions,
  SAFE_DIVIDE(COUNTIF(converted), COUNT(*))                        AS session_conversion_rate,
{% for c in conversions %}
  SUM(conv_{{ c.key|ident }})                                      AS conv_{{ c.key|ident }},
  SUM(conv_{{ c.key|ident }}_value)                                AS conv_{{ c.key|ident }}_value,
{% endfor %}
  SUM(purchase_revenue)                                            AS purchase_revenue
{%- endmacro %}

{% macro session_filters(filters) -%}
{% for col, val in (filters or {}).items() %}
  AND CAST({{ col|ident }} AS STRING) = {{ val|str }}
{% endfor %}
{%- endmacro %}

{% macro group_by_n(n) -%}
{% if n > 0 %}GROUP BY {% for i in range(1, n + 1) %}{{ i }}{{ ", " if not loop.last }}{% endfor %}{% endif %}
{%- endmacro %}
