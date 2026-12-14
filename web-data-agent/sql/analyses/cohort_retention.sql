-- First-visit cohorts and the share of each cohort active N periods later.
WITH first AS (
  SELECT user_pseudo_id, DATE_TRUNC(MIN(session_date), {{ 'WEEK(MONDAY)' if grain == 'week' else 'MONTH' }}) AS cohort
  FROM {{ model('sessions') }}
  GROUP BY 1
),
act AS (
  SELECT DISTINCT s.user_pseudo_id, f.cohort,
         DATE_TRUNC(s.session_date, {{ 'WEEK(MONDAY)' if grain == 'week' else 'MONTH' }}) AS period
  FROM {{ model('sessions') }} s JOIN first f USING (user_pseudo_id)
  WHERE f.cohort BETWEEN {{ start_date|date }} AND {{ end_date|date }}
)
SELECT
  cohort,
  DATE_DIFF(period, cohort, {{ 'WEEK' if grain == 'week' else 'MONTH' }}) AS periods_since_first,
  COUNT(DISTINCT user_pseudo_id) AS active_users
FROM act
GROUP BY 1, 2
ORDER BY 1, 2
