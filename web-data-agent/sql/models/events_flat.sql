{% import '_macros.sql' as m %}
-- events_flat: one row per GA4 event with the parameters the agent needs
-- pulled out of the nested event_params array, plus page and step indexes.
WITH raw AS (
  SELECT
    {{ m.parse_event_date('event_date') }}                              AS event_date,
    TIMESTAMP_MICROS(event_timestamp)                                   AS event_ts,
    event_timestamp                                                     AS event_timestamp_us,
    event_name,
    user_pseudo_id,
    user_id,
    {{ m.param_int('ga_session_id') }}                                  AS ga_session_id,
    {{ m.param_int('ga_session_number') }}                              AS ga_session_number,
    {{ m.param_str('page_location') }}                                  AS page_location,
    {{ m.param_str('page_title') }}                                     AS page_title,
    {{ m.param_str('page_referrer') }}                                  AS page_referrer,
    {{ m.param_int('engagement_time_msec') }}                           AS engagement_time_msec,
    {{ m.param_str('session_engaged') }}                                AS session_engaged,
    {{ m.param_int('entrances') }}                                      AS entrances,
    {{ m.param_int('percent_scrolled') }}                               AS percent_scrolled,
    {{ m.param_str(cfg.get('forms.form_id_param', 'form_id')) }}        AS form_id,
    {{ m.param_str(cfg.get('friction.search_term_param', 'search_term')) }} AS search_term,
    {{ m.param_str('link_url') }}                                       AS link_url,
    {{ m.param_str('outbound') }}                                       AS outbound,
    -- traffic source for this event (first event of a session normally carries it)
    {% if cfg.get('channel_grouping.source_strategy') == 'last_click_field' %}
    session_traffic_source_last_click.manual_campaign.source            AS ev_source,
    session_traffic_source_last_click.manual_campaign.medium            AS ev_medium,
    session_traffic_source_last_click.manual_campaign.campaign_name     AS ev_campaign,
    FALSE                                                               AS ev_gclid,
    {% else %}
    COALESCE(collected_traffic_source.manual_source, {{ m.param_str('source') }})          AS ev_source,
    COALESCE(collected_traffic_source.manual_medium, {{ m.param_str('medium') }})          AS ev_medium,
    COALESCE(collected_traffic_source.manual_campaign_name, {{ m.param_str('campaign') }}) AS ev_campaign,
    (collected_traffic_source.gclid IS NOT NULL OR collected_traffic_source.dclid IS NOT NULL) AS ev_gclid,
    {% endif %}
    device.category                                                     AS device_category,
    device.operating_system                                             AS operating_system,
    device.web_info.browser                                             AS browser,
    device.language                                                     AS language,
    geo.country                                                         AS country,
    geo.region                                                          AS region,
    geo.city                                                            AS city,
    {% for c in conversions %}
    {% if c.value_param %}
    IF(event_name = {{ c.event_name|str }}, {{ m.param_num(c.value_param) }}, NULL) AS conv_value_{{ c.key|ident }},
    {% else %}
    CAST(NULL AS FLOAT64)                                               AS conv_value_{{ c.key|ident }},
    {% endif %}
    {% endfor %}
    ecommerce.purchase_revenue                                          AS purchase_revenue
  FROM {{ m.source_events(start_date, end_date) }}
),
keyed AS (
  SELECT
    *,
    CONCAT(user_pseudo_id, '.', CAST(ga_session_id AS STRING))         AS session_key,
    {{ m.url_path('page_location') }}                                   AS page_path_raw,
    {{ m.url_host('page_referrer') }}                                   AS referrer_host
  FROM raw
  WHERE user_pseudo_id IS NOT NULL AND ga_session_id IS NOT NULL
),
enriched AS (
  SELECT
    *,
    -- normalise trailing slashes so /services and /services/ are one page
    IF(LENGTH(page_path_raw) > 1 AND ENDS_WITH(page_path_raw, '/'),
       SUBSTR(page_path_raw, 1, LENGTH(page_path_raw) - 1), page_path_raw) AS page_path
  FROM keyed
)
SELECT
  e.*,
  {{ page_group_case('e.page_path') }}                                  AS page_group,
  REGEXP_CONTAINS(IFNULL(e.page_title, ''), {{ cfg.get('page_grouping.not_found_title_regex', '404')|regex }}) AS is_not_found,
  e.event_name IN {{ (cfg.get('forms.start_events') or [])|list }}
  {% if cfg.get('forms.start_page_regex') %}
    OR (e.event_name = 'page_view' AND REGEXP_CONTAINS(IFNULL(e.page_path, ''), {{ cfg.get('forms.start_page_regex')|regex }}))
  {% endif %}                                                           AS is_form_start,
  e.event_name IN {{ (cfg.get('forms.submit_events') or [])|list }}     AS is_form_submit,
  e.event_name IN {{ (cfg.get('friction.custom_events') or [])|list }}  AS is_custom_friction,
  {% for c in conversions %}
  e.event_name = {{ c.event_name|str }}                                 AS is_conv_{{ c.key|ident }},
  {% endfor %}
  -- page_view index inside the session: every event is tied to the page it happened on
  COUNTIF(e.event_name = 'page_view') OVER (
    PARTITION BY e.session_key
    ORDER BY e.event_timestamp_us, IF(e.event_name = 'page_view', 0, 1)
    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)                   AS pv_index,
  ROW_NUMBER() OVER (
    PARTITION BY e.session_key
    ORDER BY e.event_timestamp_us, IF(e.event_name = 'page_view', 0, 1)) AS event_seq
FROM enriched e
