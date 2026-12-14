# GA4 + BigQuery data agent: use case catalogue

Dec 14, 2026 · @Rohit Kumar

## How to read this catalogue

The catalogue holds 140 use cases for a GA4 + BigQuery data agent in 13 categories; 52 are P1, and nearly all of those need only SQL. Every use case is anchored, where it fits, to the team's core KPIs: traffic, form users, web-to-form %, form submit rate and submit rate.

Each category is one table with the same five columns: the use case, the business value it unlocks, the GA4 fields or events it needs, the method, and a priority.

| Label | Meaning |
| --- | --- |
| P1 | Build in the first release. High value, runs on the standard GA4 export with SQL or simple Python. |
| P2 | Second wave. Needs Python statistics or ML, or extra tracking such as custom events. |
| P3 | Advanced. Needs extra data (CRM, ad cost, user\_id) or heavier modelling. |
| SQL | Runs fully as a BigQuery query. |
| Python stats | BigQuery extracts the data; Python (pandas, scipy, statsmodels) does tests, decomposition or forecasting. |
| Python ML | BigQuery builds features; Python trains and scores (scikit-learn, LightGBM, lifetimes, Prophet); scores are written back to a BigQuery table. No BigQuery ML is used anywhere. |

Table names are placeholders in double braces, such as `{{PROJECT}}.{{GA4_DATASET}}.events_*`. Replace them once in the agent's config and every query picks them up.

## Data foundation

The agent should never query raw `events_*` for every question. It builds a small set of modelled tables once a day, and almost every use case reads those.

### Source tables (placeholders)

| Placeholder | What it is | Needed for |
| --- | --- | --- |
| `{{PROJECT}}.{{GA4_DATASET}}.events_*` | GA4 daily export, one row per event, sharded by date | Everything |
| `{{PROJECT}}.{{GA4_DATASET}}.events_intraday_*` | Today's streaming events; deleted once the daily table lands | Same-day monitoring only |
| `{{PROJECT}}.{{GA4_DATASET}}.pseudonymous_users_*` | Optional GA4 user-data export: lifetime metrics, audiences, GA4's own purchase and churn scores | Benchmarking Python models, audiences |
| `{{PROJECT}}.{{CRM_LEADS_TABLE}}` | Optional CRM leads with outcome (qualified, won, value) | Lead quality, lead scoring |
| `{{PROJECT}}.{{AD_COST_TABLE}}` | Optional ad spend by date, channel, campaign | CPA, ROAS, MMM |
| `{{PROJECT}}.{{SEARCH_CONSOLE_TABLE}}` | Optional Search Console bulk export | SEO queries, content gaps |
| `{{PROJECT}}.{{MODEL_DATASET}}.page_map` | A table you maintain: URL regex to page type (home, service, blog, contact, landing) | Home and service page reports |

### Schema facts the agent must know

- `event_params` and `user_properties` are repeated key/value records. Every parameter is read with `(SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'page_location')`.
- A session key is `user_pseudo_id` + the `ga_session_id` event parameter. `ga_session_number` tells new from returning.
- `session_traffic_source_last_click` holds session-scoped last-click source, medium and campaign (manual, Google Ads and cross-channel). Use it for channel reporting.
- `collected_traffic_source` holds the raw UTM values, `gclid` and `dclid` sent with an event. Use it for UTM hygiene and click-ID checks.
- `traffic_source` is the user's first-touch source, and it is empty in intraday tables.
- `privacy_info.analytics_storage` shows consent state. BigQuery has no consent modelling, so totals will run below the GA4 interface.
- `batch_page_id`, `batch_ordering_id` and `batch_event_index` order events within a page when timestamps tie.
- `is_active_user`, `user_ltv`, `ecommerce` and `items` are ready-made for engagement, lifetime value and product analysis.

### Modelled tables the agent builds daily

| Table | Grain | Key columns |
| --- | --- | --- |
| `{{MODEL_DATASET}}.stg_events` | Event | Flattened params: page\_location, page\_path, page\_title, page\_referrer, engagement\_time\_msec, percent\_scrolled, form\_id, link\_url, search\_term |
| `{{MODEL_DATASET}}.sessions` | Session | Landing and exit page, source, medium, campaign, channel\_group, device, browser, country, engaged flag, pageviews, engagement time, form\_start, form\_submit, key events, revenue |
| `{{MODEL_DATASET}}.pageviews` | Page view | Sequence number, previous and next page, time on page, entrance and exit flags, page\_type |
| `{{MODEL_DATASET}}.users` | User | First touch, first and last seen, sessions, conversions, lifetime value |
| `{{MODEL_DATASET}}.daily_kpis` | Day × channel × device × country × page\_type | Every core KPI below, ready for trends and anomaly checks |
| `{{MODEL_DATASET}}.predictions_*` | User or session | Scores written back by Python models |

### Core KPI definitions

These are working definitions, built from GA4's `form_start` and `form_submit` events. Confirm them against how the team reports today and the agent will use whatever is set here.

| KPI | Definition | Grain |
| --- | --- | --- |
| Traffic | Distinct users (or sessions, set once) in the period | User or session |
| Form users | Distinct users who fired `form_start` | User |
| Web to form % | Form users ÷ traffic | User |
| Form submit rate | Users who fired `form_submit` ÷ form users | User |
| Submit rate | Users who fired `form_submit` ÷ traffic | User |

Submit rate = web to form % × form submit rate, so any change in submit rate splits cleanly into "fewer people start forms" versus "more people abandon them". The agent should always report that split.

If forms are tracked with custom events (for example `generate_lead` or a `form_id` per form), map them in config so the KPIs can be cut per form.

### Sessions table, sketch

```sql
CREATE OR REPLACE TABLE `{{PROJECT}}.{{MODEL_DATASET}}.sessions`
PARTITION BY session_date AS
WITH e AS (
  SELECT
    PARSE_DATE('%Y%m%d', event_date) AS event_date,
    user_pseudo_id,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'ga_session_id') AS ga_session_id,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'ga_session_number') AS ga_session_number,
    event_timestamp, event_name,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'page_location') AS page_location,
    (SELECT value.string_value FROM UNNEST(event_params) WHERE key = 'session_engaged') AS session_engaged,
    (SELECT value.int_value FROM UNNEST(event_params) WHERE key = 'engagement_time_msec') AS engagement_time_msec,
    session_traffic_source_last_click.cross_channel_campaign.source AS source,
    session_traffic_source_last_click.cross_channel_campaign.medium AS medium,
    session_traffic_source_last_click.cross_channel_campaign.campaign_name AS campaign,
    device.category AS device_category, device.web_info.browser AS browser,
    geo.country AS country,
    ecommerce.purchase_revenue AS revenue
  FROM `{{PROJECT}}.{{GA4_DATASET}}.events_*`
  WHERE _TABLE_SUFFIX BETWEEN @start_suffix AND @end_suffix
)
SELECT
  CONCAT(user_pseudo_id, '.', CAST(ga_session_id AS STRING)) AS session_key,
  user_pseudo_id,
  MIN(event_date) AS session_date,
  MAX(ga_session_number) = 1 AS is_new_user,
  ARRAY_AGG(IF(event_name = 'page_view', page_location, NULL) IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS landing_page,
  ARRAY_AGG(IF(event_name = 'page_view', page_location, NULL) IGNORE NULLS ORDER BY event_timestamp DESC LIMIT 1)[SAFE_OFFSET(0)] AS exit_page,
  ANY_VALUE(source) AS source, ANY_VALUE(medium) AS medium, ANY_VALUE(campaign) AS campaign,
  ANY_VALUE(device_category) AS device_category, ANY_VALUE(browser) AS browser, ANY_VALUE(country) AS country,
  COUNTIF(event_name = 'page_view') AS pageviews,
  MAX(session_engaged = '1') AS is_engaged,
  SUM(engagement_time_msec) / 1000 AS engagement_sec,
  COUNTIF(event_name = 'form_start') > 0 AS started_form,
  COUNTIF(event_name = 'form_submit') > 0 AS submitted_form,
  SUM(revenue) AS revenue
FROM e
GROUP BY session_key, user_pseudo_id
```

The `channel_group` column is added from the grouping rules in the next section. Always filter `_TABLE_SUFFIX`, and have the agent dry-run each query to check bytes scanned before running it.

## Acquisition and channel analytics

Channel grouping is the first thing to build: every other report is cut by it. The agent reproduces GA4's default channel rules in SQL, then layers your own overrides (for example Paid Search split into Brand and Non-brand, or AI assistants as their own channel).

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Custom channel grouping | One trusted definition of Paid Search, Organic Search, Paid Social and so on, editable without GA4 admin access | session\_traffic\_source\_last\_click source, medium, campaign; gclid in collected\_traffic\_source | SQL CASE rules | P1 |
| Channel KPI scorecard | Traffic, form users, web to form %, form submit rate, submit rate and revenue per channel, side by side | sessions table + channel\_group | SQL | P1 |
| UTM and tagging hygiene audit | Finds Unassigned and (not set) traffic, mixed-case mediums, untagged email and social links that hide true channel value | collected\_traffic\_source utm fields, channel\_group = Unassigned | SQL | P1 |
| AI assistant referral tracking | Measures visits and form submits from ChatGPT, Perplexity, Gemini, Copilot and similar, a fast-growing source that GA4 lumps into Referral | source / page\_referrer domain regex | SQL | P1 |
| Landing page × channel matrix | Shows which pages convert each channel's visitors, guiding where ads and SEO should point | landing\_page, channel\_group, form\_submit | SQL | P1 |
| New versus returning mix by channel | Separates channels that acquire new audiences from those that re-engage existing ones | ga\_session\_number, channel\_group | SQL | P2 |
| Brand versus non-brand paid search | Stops brand searches from inflating paid search performance | campaign name convention, Google Ads campaign fields; keyword data from `{{AD_COST_TABLE}}` | SQL | P2 |
| Cost efficiency: CPA, cost per form submit, ROAS | Shows what each submit or sale costs per channel and campaign | sessions + `{{AD_COST_TABLE}}` | SQL | P2 |
| Referral partner quality | Ranks referring domains by submit rate, not just traffic, for partnership decisions | page\_referrer, source where medium = referral | SQL | P2 |
| Channel mix trend and seasonality | Separates a real channel decline from normal seasonal swings | daily\_kpis by channel | Python stats (STL decomposition) | P2 |
| Time and sessions to convert by first channel | Sets realistic expectations for slow channels such as SEO and display | traffic\_source (first touch), user first and submit timestamps | SQL | P2 |
| Paid and organic cannibalisation | Tests whether paid search spend replaces organic clicks you would have had anyway | daily sessions by channel + spend; Search Console clicks | Python stats (causal impact, regression) | P3 |

### Channel grouping rules, sketch

This follows GA4's published default rules in order; the first match wins. GA4 matches source against Google-maintained site lists, so the regex lists below are a starting set to extend.

```sql
CREATE TEMP FUNCTION channel_group(source STRING, medium STRING, campaign STRING) AS (
  CASE
    WHEN (source IS NULL OR source = '(direct)') AND (medium IS NULL OR medium IN ('(none)', '(not set)')) THEN 'Direct'
    WHEN REGEXP_CONTAINS(LOWER(campaign), r'cross-network') THEN 'Cross-network'
    WHEN REGEXP_CONTAINS(LOWER(source), r'chatgpt|openai|perplexity|gemini\.google|copilot|claude\.ai') THEN 'AI Assistants'  -- custom override
    WHEN REGEXP_CONTAINS(LOWER(medium), r'^(.*cp.*|ppc|retargeting|paid.*)$') THEN
      CASE
        WHEN REGEXP_CONTAINS(LOWER(campaign), r'^(.*(([^a-df-z]|^)shop|shopping).*)$') THEN 'Paid Shopping'
        WHEN REGEXP_CONTAINS(LOWER(source), r'google|bing|yahoo|baidu|duckduckgo|yandex|ecosia') THEN 'Paid Search'
        WHEN REGEXP_CONTAINS(LOWER(source), r'facebook|instagram|linkedin|twitter|^t\.co$|x\.com|pinterest|reddit|tiktok|snapchat') THEN 'Paid Social'
        WHEN REGEXP_CONTAINS(LOWER(source), r'youtube|vimeo') THEN 'Paid Video'
        ELSE 'Paid Other'
      END
    WHEN LOWER(medium) IN ('display', 'banner', 'expandable', 'interstitial', 'cpm') THEN 'Display'
    WHEN REGEXP_CONTAINS(LOWER(source), r'facebook|instagram|linkedin|twitter|^t\.co$|x\.com|pinterest|reddit|tiktok|snapchat')
      OR LOWER(medium) IN ('social', 'social-network', 'social-media', 'sm', 'social network', 'social media') THEN 'Organic Social'
    WHEN REGEXP_CONTAINS(LOWER(source), r'youtube|vimeo') OR REGEXP_CONTAINS(LOWER(medium), r'video') THEN 'Organic Video'
    WHEN REGEXP_CONTAINS(LOWER(source), r'google|bing|yahoo|baidu|duckduckgo|yandex|ecosia') OR LOWER(medium) = 'organic' THEN 'Organic Search'
    WHEN REGEXP_CONTAINS(LOWER(CONCAT(IFNULL(source, ''), '|', IFNULL(medium, ''))), r'(^|\|)(email|e-mail|e_mail|e mail)($|\|)') THEN 'Email'
    WHEN LOWER(medium) = 'affiliate' THEN 'Affiliates'
    WHEN LOWER(medium) IN ('referral', 'app', 'link') THEN 'Referral'
    WHEN LOWER(medium) = 'audio' THEN 'Audio'
    WHEN LOWER(source) = 'sms' OR LOWER(medium) = 'sms' THEN 'SMS'
    WHEN REGEXP_CONTAINS(LOWER(medium), r'push$|mobile|notification') OR LOWER(source) = 'firebase' THEN 'Mobile Push Notifications'
    ELSE 'Unassigned'
  END
);
```

Keep the rules in a config table rather than in code, so the agent can show and edit them when someone asks "why is this in Referral?".

## Customer journey and path analysis

Journeys are built from the `pageviews` table (ordered page sequences within a session) and the `sessions` table (ordered sessions within a user). Together they answer "what do people who submit a form do differently?"

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Top paths to form submit | Shows the most common page sequences that end in a submit, so those routes get protected and promoted | page\_view sequence per session, form\_submit | SQL (STRING\_AGG ordered by timestamp) | P1 |
| Next page and previous page for any page | Answers "where do people go after the home page?" and "how do they reach the contact page?" | page\_location, LAG/LEAD over event\_timestamp | SQL | P1 |
| Pages viewed before converting | Lists the content that converters consume, by page type, for content and sales enablement | pageviews joined to sessions and users with form\_submit | SQL | P1 |
| Multi-session journey length | Sessions and days from first visit to first submit, by channel and service line | ga\_session\_number, user\_first\_touch\_timestamp, submit timestamp | SQL | P1 |
| Path flow (Sankey) from home and key landing pages | A visual of where traffic splits and leaks in the first three to five steps | pageviews with step number | SQL + chart | P2 |
| Backtracking and loop detection | Flags A to B to A patterns, which signal that visitors cannot find what they want | pageviews sequence | SQL | P2 |
| Golden path discovery | Finds the paths with the highest submit rate against the site average, with enough volume to trust | paths, form\_submit | SQL + Python stats (lift with confidence intervals) | P2 |
| Journey stage mapping | Tags each page as awareness, consideration or decision and shows how users move between stages | page\_map with stage column, pageviews | SQL | P2 |
| Return triggers | Shows which channel brings users back for the session where they finally submit | sessions per user ordered, channel\_group | SQL | P2 |
| Page transition model and removal effect | Markov chain over pages: how much submit probability drops if a page is removed, which ranks pages by true influence | pageviews sequences with conversion and null end states | Python stats (Markov chain) | P2 |
| Journey archetype clustering | Groups visitors into journey types (researchers, quick deciders, job seekers, support seekers) to tailor content and remarketing | per-user sequences of page types and channels | Python ML (sequence features + k-means or HDBSCAN) | P3 |
| Cross-device journeys | Joins mobile research to desktop submits for logged-in users | user\_id across user\_pseudo\_id values | SQL | P3 |

A page sequence should use `page_path` without query strings, and collapse page reloads into one step, or the top paths fill with noise.

## Funnel and conversion analysis

The core lead funnel is traffic, then service page view, then form start, then form submit. Its two key ratios are web to form % and form submit rate. The agent should let anyone define a funnel as an ordered list of events or page types and get counts, drop-off and trend for it.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Core KPI funnel: traffic to form users to submits | The daily view of web to form %, form submit rate and submit rate, with the drop between each step | sessions, form\_start, form\_submit | SQL | P1 |
| Configurable step funnel (open and closed) | Any team can define steps such as home, service page, contact page, submit, and see counts and drop-off | event\_name, page\_type, timestamps | SQL (ordered step matching) | P1 |
| Funnel by segment | The same funnel by channel, device, country, new or returning, and landing page, to find where drop-off is worst | sessions dimensions | SQL | P1 |
| Per-form funnel | Starts, submits and submit rate per form, so the weakest form gets fixed first | form\_id, form\_name, form\_destination params | SQL | P1 |
| Micro-conversions as leading indicators | Click-to-call, email clicks, file downloads, outbound clicks, video plays: signals of intent before a form | click, file\_download, video\_start, custom call and email events | SQL | P1 |
| Submit rate change explained | Splits a change in submit rate into a web to form % effect and a form submit rate effect, then into mix shift (more mobile, more paid) versus real rate change | daily\_kpis by segment | Python stats (shift-share decomposition) | P1 |
| Significance of segment gaps | Says whether "mobile converts worse than desktop" is real or noise before anyone acts on it | segment counts | Python stats (two-proportion z-test, Bayesian beta-binomial) | P2 |
| Time between funnel steps | Shows how long people take from first service page view to form start and to submit | step timestamps | SQL | P2 |
| Drop-off drivers | Which attributes (page, device, channel, engagement, scroll) best predict who leaves at each step | session features, step reached | Python ML (gradient boosting + SHAP) | P2 |
| A/B test readout | Clean experiment results for page and form changes, with uplift and confidence | experiment and variant params (custom) | Python stats (frequentist or Bayesian, CUPED variance reduction) | P2 |
| Ecommerce funnel | view\_item, add\_to\_cart, begin\_checkout, add\_shipping\_info, add\_payment\_info, purchase | GA4 recommended ecommerce events, items | SQL | P2 |
| Lead quality funnel | Form submit to qualified lead to won deal, by channel and page, so marketing optimises for revenue rather than form volume | form\_submit with a lead ID or client ID passed to `{{CRM_LEADS_TABLE}}` | SQL | P3 |

## Website friction and UX diagnostics

Friction shows up in GA4 as exits, short engagement, repeated actions and abandoned forms. The agent should combine these into one friction score per page so the worst pages surface first, then explain which signal drives each score.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Form abandonment | Users who start but do not submit, by form, page, device and channel: the direct lever on form submit rate | form\_start without form\_submit in the session, form\_id | SQL | P1 |
| Exit rate against expectation | Flags pages with far more exits than pages of the same type, rather than just the highest exit counts | pageviews exit flag, page\_type | SQL | P1 |
| Non-engaged sessions | Where sessions under 10 seconds with one page and no key event come from (GA4's definition of not engaged) | session\_engaged, engagement\_time\_msec, landing\_page, channel | SQL | P1 |
| Site search failures | Zero-result searches, searches followed by exit, and repeated refined searches show what visitors cannot find | view\_search\_results, search\_term | SQL | P1 |
| Broken pages and 404s | Lists not-found pages, how often they are hit and which referrers or internal links send traffic there | page\_title or a custom 404 event, page\_referrer | SQL | P1 |
| Device and browser gaps | Finds browser, OS or screen combinations where web to form % or submit rate falls far below the norm, which often means a rendering bug | device.web\_info.browser, browser\_version, operating\_system, category | SQL + Python stats (outlier test) | P1 |
| Composite friction score per page | One ranked list of pages to fix, weighting exits, low engagement, backtracking, form abandonment and errors by traffic | pageviews, sessions, events | Python stats (weighted index, z-scores) | P2 |
| Rage and repeat behaviour | Same page reloaded several times, form started repeatedly, or rapid repeated clicks point to broken elements | repeat page\_view on same page\_path, repeat form\_start; custom click events | SQL | P2 |
| Scroll depth shortfall | Pages where few users reach the call to action, so it should move up | percent\_scrolled (GA4 sends 90% only; add 25, 50, 75 via GTM) | SQL | P2 |
| Dead-end pages | Pages with traffic but no onward click, no next page and no conversion | pageviews next page null, click events | SQL | P2 |
| Organic pogo-sticking | Organic entrances that leave in seconds signal a mismatch between search intent and page content | landing\_page, channel = Organic Search, engagement\_time\_msec | SQL | P2 |
| Page speed against conversion | Shows how much slow LCP or poor INP costs in submit rate, which justifies development work | Core Web Vitals sent as custom events (web-vitals library) | SQL + Python stats (binned regression) | P3 |
| JavaScript and form errors | Error volume by page and browser; validation errors per form field | exception or custom form\_error event with field name | SQL | P3 |

Several of these need tracking that GA4 does not send by default: extra scroll thresholds, form field errors, Core Web Vitals and JS errors. The agent should list these as tracking gaps when asked, rather than return empty results.

## Page and content performance

Every page report depends on the `page_map` table, which tags each URL as home, service, blog, contact, landing or other. With it, the agent can answer "how is the home page doing?" and "which service page converts best?" without anyone writing a URL filter.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Home page scorecard | Entrances, engagement rate, click-through to service pages, CTA clicks, where visitors go next, and the submit rate of sessions that saw the home page | pageviews where page\_type = home, next page, click events, form\_submit | SQL | P1 |
| Service page scorecard | Per service: views, entrances, engagement time, scroll, contact clicks, web to form % and submit rate of viewers, and assisted submits | pageviews where page\_type = service, sessions | SQL | P1 |
| Landing page performance | Entrances, engaged rate, web to form % and submit rate per landing page, by channel | sessions landing\_page | SQL | P1 |
| Content group performance | The same KPIs rolled up by page type and service line, for leaders who do not think in URLs | page\_map, pageviews | SQL | P1 |
| Page value and assisted submits | Credits each page that appears before a submit, so supporting pages such as case studies and pricing get their due | pageviews in sessions or user journeys ending in form\_submit | SQL | P2 |
| Content decay detection | Flags pages whose organic entrances have fallen steadily over 90 days, so they get refreshed before they drop out of search | daily organic entrances per page | Python stats (trend regression, Mann-Kendall test) | P2 |
| Blog to service crossover | Which articles send readers on to service pages and forms, and which leave them stranded | pageviews next page by page\_type | SQL | P2 |
| CTA and internal link effectiveness | Click rate of each button and link, and the submit rate of people who click it | click events with link\_url, link\_text or a custom cta\_id | SQL | P2 |
| Page change impact | Measures a redesign, a new headline or a form change by comparing before and after against unchanged pages | daily page KPIs, change log date | Python stats (difference in differences, causal impact) | P2 |
| Engagement quality by content | Engagement time per view and scroll depth against expected reading time, to spot thin or overlong pages | engagement\_time\_msec, percent\_scrolled; word count from CMS | SQL | P3 |
| Content gap finder | Search terms on site and in Google that have no good page, ranked by volume | search\_term; `{{SEARCH_CONSOLE_TABLE}}` queries and landing pages | SQL + Python (text similarity) | P3 |
| Organic landing page and query match | Pairs Search Console queries with GA4 engagement and submits per landing page, to see which rankings bring leads, not just clicks | `{{SEARCH_CONSOLE_TABLE}}` joined on URL and date | SQL | P3 |

## Geo, device and technology analysis

GA4 derives `geo` from IP address and `device` from the user agent. Both are on every event, so every KPI can be cut by country, region, city, device category, OS and browser at no extra tracking cost.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Country KPI scorecard | Traffic, form users, web to form %, submit rate and revenue per country, with trend | geo.country, sessions | SQL | P1 |
| Device category gap | Mobile versus desktop versus tablet on every KPI, the most common source of a hidden conversion gap | device.category | SQL | P1 |
| Market opportunity map | Countries with high traffic but low submit rate (fix the experience) or high submit rate but low traffic (invest in reach) | geo.country, KPIs | SQL | P1 |
| Region and city analysis for service areas | Shows demand inside and outside the areas you serve, for local SEO, ad targeting and sales coverage | geo.region, geo.city, geo.metro | SQL | P2 |
| Language mismatch | Visitors whose browser language differs from the page language, a signal for localisation | device.language, page path language segment | SQL | P2 |
| Local time patterns | Hour of day and day of week in the visitor's own time zone, for ad scheduling and call-centre staffing | event\_timestamp, device.time\_zone\_offset\_seconds | SQL | P2 |
| Spam and bot traffic by geo | Flags countries or cities with zero engagement and data-centre patterns that pollute KPIs | geo, engagement\_time\_msec, session\_engaged, browser | SQL + Python ML (Isolation Forest) | P2 |
| OS and browser version trends | Plans support and QA around the browsers your visitors actually use | device.operating\_system\_version, web\_info.browser\_version | SQL | P3 |
| Country demand forecast | Expected traffic and submits by country for the next quarter, for budget and expansion planning | daily\_kpis by country | Python stats (Prophet or SARIMAX) | P3 |

## User behaviour, engagement and segmentation

Behaviour analysis turns raw events into a profile per user: how often they come, how deep they go, what they look at and how close they are to submitting. Those profiles drive both segmentation and the predictive models in a later section.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Engagement overview | Engaged sessions, engagement rate, engagement time per session and per user, pages per session, by any dimension | session\_engaged, engagement\_time\_msec, page\_view | SQL | P1 |
| New versus returning behaviour | How returning visitors differ in pages viewed, web to form % and submit rate | ga\_session\_number | SQL | P1 |
| Visit frequency and recency | Distribution of sessions per user and days since last visit, to size the warm audience for remarketing | users table | SQL | P1 |
| Rule-based intent score | Scores each user on clear signals (pricing or contact page seen, two or more service pages, return visit, CTA click), so sales and remarketing focus on warm visitors | pageviews, click events, sessions | SQL (weighted rules) | P1 |
| Service interest profile | Which service lines each visitor explored, for personalised follow-up and audience building | pageviews by service page\_type | SQL | P2 |
| Engagement depth versus conversion curve | Shows the point (pages, seconds, sessions) after which submit rate jumps, which sets targets for content | sessions binned by depth | SQL + Python stats | P2 |
| Behavioural RFE segments | Recency, frequency and engagement scores per user, the web equivalent of RFM | users table | SQL (NTILE scoring) | P2 |
| Behavioural persona clustering | Data-driven personas from behaviour features (content mix, depth, device, channel, time of day) | per-user feature table | Python ML (k-means, Gaussian mixture or HDBSCAN, with silhouette checks) | P2 |
| Content affinity | Which service and content pages are viewed together, for cross-linking and bundle offers | page sets per session | Python ML (association rules with mlxtend) | P3 |
| Logged-in versus anonymous behaviour | Compares known customers to prospects, if a login or client portal exists | user\_id present or absent | SQL | P3 |
| Consent impact | Share of events with analytics consent denied, by country and device, to size how much the data undercounts | privacy\_info.analytics\_storage, ads\_storage | SQL | P2 |

## Retention, cohorts and lifetime value

Cohorts group users by the week or month of their first visit and track what they do afterwards. For a lead-generation site this answers "how long do prospects take to submit, and do they come back?"; for ecommerce it answers "which channels bring customers who buy again?".

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Acquisition cohort retention | Share of each weekly or monthly cohort that returns in later periods, by first channel | user\_first\_touch\_timestamp, traffic\_source, session dates | SQL | P1 |
| Return visit rate | Share of new users who return within 7 and 30 days, by channel and landing page | users and sessions tables | SQL | P1 |
| Cumulative submit curve by cohort | Share of a cohort that has submitted after 1, 7, 30 and 90 days, which shows how long nurture takes | first visit and first form\_submit timestamps | SQL | P2 |
| Lifetime value by acquisition channel | Revenue, or submits times an agreed lead value, per user by first channel and campaign, to set allowable CPA | user\_ltv, traffic\_source; lead value from `{{CRM_LEADS_TABLE}}` | SQL | P2 |
| Repeat purchase interval | Typical days between orders, to time remarketing and email (ecommerce) | purchase events per user | SQL | P2 |
| Time to return or convert | Survival curves of time to return and time to submit, by segment, handling users who have not yet converted | user event timestamps | Python stats (Kaplan-Meier and Cox models with lifelines) | P3 |
| Probabilistic customer lifetime value | Predicted future purchases and value per customer (ecommerce or repeat services) | purchase dates and values per user | Python ML (BG/NBD + Gamma-Gamma with lifetimes or PyMC-Marketing) | P3 |
| Cohort quality by campaign | Compares cohorts from each campaign on return rate, submit rate and value, not just first-session metrics | cohort tables + campaign | SQL | P2 |

## Attribution and marketing effectiveness

The BigQuery export does not include GA4's data-driven attribution credit, so the agent builds its own models from user-level session sequences. Showing several models side by side is more honest than any single one: channels that look weak on last click but strong on first touch are feeding the funnel.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| First, last and last non-direct click | The three basic views of which channels win form submits, compared in one table | ordered sessions per user, channel\_group, form\_submit | SQL | P1 |
| Assisted submits by channel | Counts the submits each channel touched without being last, which protects upper-funnel budgets | user touch sequences in a lookback window (for example 30 or 90 days) | SQL | P1 |
| Path length and time lag | Number of touches and days before a submit, by first channel | user touch sequences | SQL | P1 |
| Rule-based multi-touch models | Linear, time-decay and position-based (40/20/40) credit per channel and campaign | user touch sequences | SQL | P2 |
| Markov chain attribution | Data-driven credit from the removal effect of each channel in the transition graph | channel paths with conversion and null outcomes | Python stats (Markov chain) | P2 |
| Shapley value attribution | Game-theory credit based on each channel's marginal contribution across all combinations | channel sets per converting and non-converting user | Python (Shapley, simplified ordered version for many channels) | P3 |
| Marketing mix modelling | Estimates each channel's incremental submits and the return on extra spend, including offline media, without user-level tracking | weekly KPIs from `daily_kpis` + `{{AD_COST_TABLE}}` + offline spend | Python ML (Google Meridian or PyMC-Marketing, Bayesian) | P3 |
| Incrementality from geo tests | Measures true lift from a campaign by comparing test and control regions | daily KPIs by geo.region | Python stats (synthetic control, causal impact) | P3 |
| Budget reallocation advice | Recommends moving spend between channels using response curves from the mix model | MMM output | Python (optimisation with scipy) | P3 |

The agent should state the model and lookback window in every attribution answer, because the same data can give very different credit under different rules.

## Predictive analytics in Python

All models follow one pattern: BigQuery SQL builds a feature table, Python pulls it with the `google-cloud-bigquery` client into pandas, trains and scores, then writes scores to `{{MODEL_DATASET}}.predictions_<model>` with a run date. The agent reads predictions like any other table, so answering "which visitors are most likely to submit this week?" is just a query.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Traffic and submit forecast | Expected traffic, form users and submits for the next 4 to 12 weeks, with ranges, for targets and staffing | daily\_kpis | Python stats (Prophet, or SARIMAX in statsmodels; holidays as regressors) | P1 |
| Submit propensity per user | Probability that each recent visitor submits a form in the next 7 days, for remarketing audiences and sales focus | 28-day behaviour features: sessions, service pages, pricing or contact views, engagement time, channel, device, country, recency | Python ML (LightGBM or XGBoost, time-based train and test split, calibrated probabilities) | P2 |
| Conversion drivers explained | Ranks what most raises or lowers the chance of submitting, as plain-language insight for the business | propensity model | Python ML (SHAP values) | P2 |
| Lead scoring with outcomes | Predicts which submits become qualified or won, so sales calls the best leads first | form\_submit sessions + journey features + `{{CRM_LEADS_TABLE}}` outcome | Python ML (gradient boosting, logistic regression baseline) | P2 |
| Non-return (churn) prediction | Flags engaged visitors or customers likely not to return, for timely nurture | users table, recency and frequency features | Python ML (gradient boosting or survival model) | P3 |
| Revenue forecast | Daily revenue forecast and expected month-end total (ecommerce or lead value) | daily\_kpis revenue | Python stats (Prophet, ETS) | P2 |
| In-session conversion scoring | Scores live sessions from intraday events, for on-site prompts such as a chat offer | events\_intraday\_\* features | Python ML (lightweight model served on Cloud Run) | P3 |
| Next page and content recommendation | Suggests the next service or article each visitor is most likely to need | page sequences, co-visitation | Python ML (item-to-item co-visitation, implicit ALS, or Markov next-step model) | P3 |
| Predicted lifetime value | Predicts the value of new users from early behaviour, to bid more for high-value audiences | first 7 days of behaviour, later value | Python ML (regression with gradient boosting) | P3 |
| Uplift modelling | Finds who is persuadable by an offer or campaign, rather than who would convert anyway | experiment or campaign exposure + outcome | Python ML (two-model or meta-learners with causalml or scikit-uplift) | P3 |
| Benchmark against GA4 predictions | Compares your Python scores with GA4's own purchase and churn scores, when the user-data export is enabled | pseudonymous\_users\_\* predictions | SQL + Python | P3 |

### Running the models

- Schedule extract, train and score as one Python job (Cloud Run job, Cloud Composer or a cron runner). Retrain weekly or monthly; score daily.
- Keep features in SQL views so training and scoring use identical logic, and log model version, metrics (AUC, calibration, MAPE) and feature drift with each run.
- Hold out the most recent weeks for testing. A random split leaks future behaviour into training and inflates accuracy.
- Store only pseudonymous IDs in prediction tables. Activation to ad platforms goes through GA4 audiences or the ads APIs, never with raw personal data.

## Monitoring, anomaly detection and recommendations

This is what makes it an agent rather than a dashboard: it watches the KPIs on its own, explains what changed, and proposes what to do next, ranked by expected impact.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Natural-language questions | Anyone asks "why did submits drop last week on mobile?" and gets an answer with numbers and a chart | semantic layer over the modelled tables | LLM writes SQL against documented tables, dry-runs, then runs | P1 |
| Daily KPI anomaly detection | Alerts when traffic, web to form %, form submit rate or submit rate moves outside its normal range for that weekday | daily\_kpis by channel, device, country, page type | Python stats (seasonal baseline with robust z-score, Prophet intervals) | P1 |
| Root-cause drill-down | When a KPI moves, finds which channel, page, device or country explains most of the change | daily\_kpis across dimensions | SQL + Python (contribution analysis, ranked by share of change) | P1 |
| Tracking breakage alerts | Catches a missing form\_submit event, a spike in (not set) or Unassigned, or a parameter that stopped arriving, before reports go wrong | event counts by name and parameter coverage per day | SQL | P1 |
| Weekly performance summary | An automatic written summary of KPIs, top movers, wins and risks, ready to send to stakeholders | daily\_kpis, anomalies, forecasts | SQL + LLM narration | P1 |
| Ranked opportunity list | Scores every page, channel and segment by traffic × gap to benchmark × lead value, so the team fixes what matters most first | outputs of friction, funnel and page sections | SQL + Python | P1 |
| Alerts to chat and email | Sends anomalies and the weekly summary to Slack, Teams or email | agent outputs | Python (webhooks) | P2 |
| Target and pacing tracking | Shows progress against monthly targets and the forecast landing point | daily\_kpis, forecast, targets table | SQL + Python | P2 |
| What-if simulator | "If the contact form submit rate rose 5 points, how many extra leads per month?" | funnel rates and volumes | Python | P2 |
| Experiment idea generator | Turns friction and funnel findings into test hypotheses with expected impact and the metric to judge them | friction scores, funnel gaps | LLM over agent findings | P2 |

Every recommendation should carry its evidence (the numbers and the query) and a confidence level, so people can check it rather than take it on trust.

## Lead-generation and ecommerce use cases

The site's KPIs point to lead generation, so those rows come first. The ecommerce rows apply only if the site sells online and sends GA4's recommended ecommerce events.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Lead channel mix: form versus call versus chat | Shows how each channel's leads arrive, so phone and chat leads are not undercounted | form\_submit, click-to-call (tel: link clicks), chat start events | SQL | P1 |
| Service interest of submitters | Which services each submitter browsed before the form, for routing and sales prep | pageviews before form\_submit, page\_map service line | SQL | P1 |
| Lead quality by source | Qualified and won rate by channel, campaign and landing page, the true measure of marketing value | lead ID or client ID passed with form\_submit, `{{CRM_LEADS_TABLE}}` | SQL | P2 |
| Offline conversion feedback | Sends qualified and won outcomes back to ad platforms so bidding optimises for real leads | gclid in collected\_traffic\_source, CRM outcomes | SQL extract + upload job | P3 |
| Lead timing | Submits by hour and weekday in local time, for sales response staffing | form\_submit timestamps, time zone offset | SQL | P2 |
| Product performance | Views, add-to-cart rate, purchase rate and revenue per product, brand and category | items, view\_item, add\_to\_cart, purchase | SQL | P2 |
| Cart and checkout abandonment | Where and for which products buyers drop out of checkout | begin\_checkout, add\_shipping\_info, add\_payment\_info, purchase | SQL | P2 |
| List and promotion click-through | Which product lists, banners and promotions earn clicks and sales | view\_item\_list, select\_item, view\_promotion, select\_promotion | SQL | P3 |
| Market basket analysis | Products bought together, for bundles and cross-sell | items per transaction\_id | Python ML (association rules) | P3 |
| Coupon and discount effect | Whether coupons lift conversion or just discount orders that would happen anyway | items.coupon, ecommerce values | SQL + Python stats | P3 |
| Refund analysis | Refund rate by product, channel and campaign | refund event, ecommerce.refund\_value | SQL | P3 |
| Price sensitivity | How conversion changes with price across products and time | item price, purchase rate | Python stats (elasticity regression) | P3 |

## Data quality, governance and privacy

An agent that answers confidently from broken data does more harm than no agent. These checks run before the daily build and their results travel with every answer.

| Use case | Business value | GA4 data | Method | Priority |
| --- | --- | --- | --- | --- |
| Export completeness check | Confirms yesterday's `events_` table landed with a normal row count before any report runs | INFORMATION\_SCHEMA, row counts per day | SQL | P1 |
| Event and parameter coverage | Tracks new, missing or renamed events and parameters, and the share of events carrying each key parameter | event\_name, event\_params keys per day | SQL | P1 |
| Internal and bot traffic filtering | Removes office IPs (via a traffic\_type parameter), developer traffic and bot patterns from KPIs | traffic\_type param, debug\_mode, engagement patterns | SQL | P1 |
| PII leakage scan | Finds emails, phone numbers or names in page URLs, page titles or parameters, which breach GA4 terms and privacy law | page\_location query strings, event\_params values | SQL (regex) | P1 |
| Duplicate transactions and submits | Finds the same transaction\_id or form submit counted twice | ecommerce.transaction\_id, form\_submit per session | SQL | P1 |
| BigQuery versus GA4 interface reconciliation | Explains expected gaps (no consent modelling, no thresholding, approximate counts in the interface) so stakeholders trust the numbers | daily\_kpis versus GA4 Data API totals | SQL + Python | P2 |
| Query cost guard | Dry-runs every agent query and blocks ones that scan too much or skip the date filter | BigQuery dry-run bytes | Python | P1 |
| Access control and retention | Authorised views and row-level security so each team sees only its data; retention aligned with policy | IAM, dataset policies | BigQuery configuration | P2 |
| Consent coverage trend | Share of traffic with consent granted over time and by country, so KPI changes caused by consent banners are not misread | privacy\_info | SQL | P2 |

## Agent design and build order

The agent is a planner with two tools, SQL and Python, both working off one modelled dataset. The catalogue above becomes its menu: each use case is a stored entry it can match a question to.

_Diagram: agent architecture · planner, two tools, one model dataset. See the [online version of this catalogue](https://claude.ai/artifact/QA1qRrq2Zy6L7KyPxvWhW9) for the figure._

Raw GA4 events are flattened once a day; the agent and the Python jobs read and write only the modelled dataset, which keeps answers consistent and queries cheap.

### How the agent uses the catalogue

- Store each use case as a config entry: id, example questions, required tables and events, SQL template or Python function, KPIs, default chart and priority.
- Before answering, check the entry's required events against the coverage table. If one is missing, report a tracking gap instead of an empty result.
- Answer every KPI question with the split of submit rate into web to form % and form submit rate.
- State the date range, KPI definition, attribution model and data caveats (consent, bot filtering) with each answer.
- Attach the query or notebook used, so any number can be checked.

### Build order

_Diagram: build order · 3 phases, 2 gates. See the [online version of this catalogue](https://claude.ai/artifact/QA1qRrq2Zy6L7KyPxvWhW9) for the figure._

Phase 1 delivers the 52 P1 use cases with SQL alone; Phase 2 adds the Python statistics and ML once phase 1 numbers match the team's existing reports; Phase 3 starts when CRM outcomes and ad cost data are joined in.

## Sources

- [GA4 BigQuery Export schema](https://support.google.com/analytics/answer/7029846): event table fields, including collected\_traffic\_source, session\_traffic\_source\_last\_click, privacy\_info and batch fields
- [GA4 traffic attribution data in BigQuery](https://developers.google.com/analytics/bigquery/traffic-attribution-data): scope of traffic\_source versus session\_traffic\_source\_last\_click
- [GA4 BigQuery Export overview](https://support.google.com/analytics/answer/9358801): daily versus intraday tables
- [GA4 BigQuery Export user-data schema](https://support.google.com/analytics/answer/12769371): user tables, lifetime metrics and GA4 predictions
- [GA4 default channel group rules](https://support.google.com/analytics/answer/9756891): rules and medium regex used in the channel grouping SQL
- [Meridian marketing mix model, open to everyone](https://blog.google/products/ads-commerce/meridian-marketing-mix-model-open-to-everyone/): Google's open-source MMM, released January 2025
