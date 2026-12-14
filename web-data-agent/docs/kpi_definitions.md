# KPI definitions

All KPIs come from one macro (`kpis()` in `sql/_macros.sql`), so every analysis, chart and agent answer uses the same definitions.

## Form KPIs (your core metrics)

| KPI | Definition | Notes |
|---|---|---|
| **Traffic** | Distinct users (`user_pseudo_id`) with a session in the window and segment | Set `forms.traffic_unit: sessions` to count sessions instead. |
| **Form users** | Distinct users who started a form **or** submitted one | A *form start* is any event in `forms.start_events` (default `form_start`, from GA4 enhanced measurement), or a page view matching `forms.start_page_regex` if you set it. Submitters always count as form users, so a missing start event can't push the submit rate above 100%. |
| **Form submitters** | Distinct users with an event in `forms.submit_events` | |
| **Web to form %** | Form users / Traffic | How much of the traffic reaches a form. |
| **Form submit rate** | Form submitters / Form users | How well the form converts once people start it (form completion). |
| **Submit rate** | Form submitters / Traffic | End-to-end rate. Submit rate = Web to form % × Form submit rate. |

### Assumptions to confirm

1. **"Traffic" is users, not sessions.** GA4 reports usually lead with users. If your team's dashboards use sessions, change `forms.traffic_unit` and every KPI switches over.
2. **"Web to form %" means reaching the form, not submitting it.** I read it as the share of traffic that becomes a form user, and "submit rate" as the share of traffic that submits. If your team uses "web to form %" for submits over traffic, the number you want is `submit_rate`.
3. **A form view counts as a form start only if you say so.** Many sites send `form_start` only when someone types into the first field. If your team counts anyone who *sees* the form page as a form user, set `forms.start_page_regex`.
4. **Users are counted per row.** When you break KPIs down by a dimension, a user who came through two channels is counted in both rows. Rows can add up to more than the total, which is standard GA4 behaviour, and the agent says so.

## Engagement and conversion

| KPI | Definition |
|---|---|
| Sessions | Distinct `user_pseudo_id` + `ga_session_id` |
| Engaged session | GA4's `session_engaged = '1'` flag, or 10 or more seconds engaged, or 2 or more page views, or a conversion |
| Engagement rate / bounce rate | Engaged sessions / sessions, and 1 minus that |
| Session conversion rate | Sessions with the primary conversion (`conversions.primary`) / sessions |
| `conv_<key>` / `conv_<key>_value` | Count and value of each configured conversion event |

## Page metrics (page_views model)

| Metric | Definition |
|---|---|
| Exit rate | Exits / views of the page |
| Single-page entrance rate | Sessions that landed on the page and left without another page view / entrances |
| Quick exit | An exit with less engaged time on the page than `friction.quick_exit_seconds` |
| Reload | The same page viewed twice in a row |
| Ping-pong | A > B > A navigation (people going back and forth looking for something) |
| Conversion after view | Sessions that converted **on or after** viewing the page / sessions that viewed it |
| Conversion index | Conversion after view / site session conversion rate (1.0 = site average) |

## Channel attribution

Session source and medium use the first non-null `collected_traffic_source` value in the session, falling back to the `source`/`medium` event parameters. A `gclid` without UTMs becomes google / cpc, a referrer without UTMs becomes `<host>` / referral, and anything else is (direct) / (none). With `channel_grouping.source_strategy: last_click_field`, the model uses GA4's `session_traffic_source_last_click` instead, which matches GA4's own session attribution more closely (it is only in exports from mid-2024 onwards).
