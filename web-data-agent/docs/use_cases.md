# Use cases

Built in this version, all available to the agent and from the CLI (`journey-agent list-analyses`):

| Area | Analysis | Answers |
|---|---|---|
| Core KPIs | `kpi_breakdown` | Traffic, form users, web to form %, form submit rate and submit rate by any 1 to 3 of: channel, source/medium, campaign, country, region, city, device, browser, OS, language, new vs returning, landing page or page group, day of week, hour, date, week, month. Each row is flagged as significantly above or below the rest. |
| | `kpi_trend` | KPIs over time, optionally split by a dimension |
| | `period_comparison` | What changed against the previous period or last year, and which segment drove it |
| Funnels | `funnel` | Ordered funnels from config, per session or per user, split by any dimension, with the biggest leak in each segment |
| Pages | `page_scorecard` | Per page or page group: exits, bounce, engagement, scroll, quick exits, conversion after view, conversion index |
| | `home_page` | Home page health: next clicks, home landers vs others, by channel and device |
| | `service_pages` | Service page scorecard, next steps, landing KPIs by channel |
| Journeys | `next_pages`, `transitions`, `top_paths` | Where people go next, the page-group transition matrix (for Sankey charts), most common paths and their conversion |
| | `channel_paths`, `time_to_convert` | Cross-session channel journeys, and the days and sessions people take to convert |
| Friction | `friction_signals` | Pages ranked by a friction score (exits, quick exits, reloads, ping-pong, searches, 404s, custom error events, form abandonment), each with its main issue |
| | `form_analysis` | Form start to submit completion per form, by device, browser or channel |
| | `tech_friction` | Browser, OS or device combinations that convert significantly worse (often a broken form or layout) |
| | `site_search` | Search terms, exits after search, conversion after search |
| Behaviour | `engagement_depth`, `user_frequency`, `cohort_retention`, `event_breakdown` | How much engagement comes before a submit, loyalty bands, retention cohorts, any tracked event |
| | `user_segments` | Behavioural clusters (k-means) with profiles and names |
| Attribution | `attribution` | First touch, last touch, linear, position-based, time-decay and Markov (data-driven) credit by channel |
| Predictive | `conversion_propensity` | Who will convert in the next N days (gradient boosting, validated on a later time period), what drives it, top prospects |
| | `return_likelihood` | Who will come back (remarketing audiences, churn risk) |
| | `forecast` | 28-day forecast of any count KPI with intervals and a backtest |
| Monitoring | `anomalies` | Unusual days in counts or rates, overall or per segment |
| Data quality | `data_quality` | Direct or unassigned spikes, missing pages, (not set) geography, submits without a start |

## Ready to add next

Each of these is a new class plus, usually, one SQL file (see "Adding a use case" in the README). They are grouped by the data they need.

**Uses the current models as they are**
- Content gap finder: blog or resource pages with high traffic but a low conversion index, as candidates for stronger CTAs.
- Landing page and channel fit: landing pages that work for one channel but fail for another, to drive ad and landing page matching.
- Campaign efficiency: once ad cost data is joined, cost per form user and per submitter, and ROAS by campaign.
- Day-part and weekday scheduling: when each channel converts best, for bid and email send-time decisions.
- Country and language mismatch: sessions whose browser language differs from the page language, and their conversion.
- New vs returning journeys: what first-time visitors need to see before they come back and convert.
- Exit intent hotspots: the last page before an exit, for sessions that showed intent (service, pricing or form views).
- 404 and broken-link report with referrer pages, so the links can be fixed.

**Needs extra tracking or data**
- Rage clicks, dead clicks and JS errors (send them as events, then list them in `friction.custom_events`).
- Field-level form drop-off (send `form_field_focus` with a field name).
- Video and file engagement against conversion (the events already land in `event_breakdown`).
- CRM join: lead quality and revenue by channel and page, if `user_id` or a lead id goes into GA4.
- Ad cost import (Google Ads or Meta exports in BigQuery) for budget allocation and marginal ROAS curves.

**More advanced models, all in Python**
- Uplift modelling to target remarketing at users whose behaviour would actually change.
- Survival analysis of time to convert (lifelines) for nurture timing.
- Next-best-page recommendation from transition probabilities.
- Causal impact of site changes and campaign launches (Bayesian structural time series on daily KPIs).
- Marketing mix model across channels using weekly spend (PyMC-Marketing or Robyn-style).
- Lead scoring that combines the propensity score with CRM outcomes.
