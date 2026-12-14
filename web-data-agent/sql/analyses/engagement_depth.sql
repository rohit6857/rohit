{% import '_macros.sql' as m %}
-- Conversion by engagement depth: page views and engaged time buckets.
SELECT
  CASE WHEN pageviews <= 1 THEN '1' WHEN pageviews = 2 THEN '2' WHEN pageviews <= 4 THEN '3-4'
       WHEN pageviews <= 7 THEN '5-7' ELSE '8+' END AS pageview_bucket,
  CASE WHEN engagement_sec < 10 THEN 'a <10s' WHEN engagement_sec < 30 THEN 'b 10-30s'
       WHEN engagement_sec < 120 THEN 'c 30s-2m' WHEN engagement_sec < 600 THEN 'd 2-10m'
       ELSE 'e 10m+' END AS engagement_bucket,
{{ m.kpis() }}
FROM {{ model('sessions') }}
WHERE {{ m.window('session_date', start_date, end_date) }}
{{ m.session_filters(filters) }}
GROUP BY 1, 2
ORDER BY 1, 2
