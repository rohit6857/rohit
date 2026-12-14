# Web data agent (GA4 + BigQuery)

An analytics agent over the Google Analytics 4 export in BigQuery. It models raw GA4 events into sessions, page views and user journeys. It then runs analyses on customer journeys, website friction, funnels, home and service page performance, channel and country cuts, user behaviour, attribution, and predictions. A Claude agent picks the right analyses to answer plain-language questions and writes recommendation reports.

- **BigQuery is used only for storage and SQL.** BigQuery ML is not used anywhere.
- **All ML runs in Python** (scikit-learn and statsmodels): propensity, return likelihood, forecasting, anomaly detection, segmentation and Markov attribution.
- **Your form KPIs are first-class**: traffic, form users, web to form %, form submit rate and submit rate, by any dimension. See [docs/kpi_definitions.md](docs/kpi_definitions.md).
- **Table names and site rules are placeholders** in `config/settings.yaml`. Replace them and nothing else needs to change.

```
GA4 export (events_*)          BigQuery: storage + SQL                  Python on your machine/server
┌──────────────────┐   ┌──────────────────────────────────┐   ┌───────────────────────────────────┐
│ events_YYYYMMDD  │──▶│ events_flat ─▶ sessions          │──▶│ analyses (SQL templates + pandas) │
│ (nested params)  │   │            └─▶ page_views        │   │ ml: propensity, forecast, ...     │
└──────────────────┘   │ sessions ─▶ user_journeys        │   │ agent: Claude + tools ─▶ reports  │
                       └──────────────────────────────────┘   └───────────────────────────────────┘
```

## Quick start

```bash
cd web-data-agent
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 1. Try it with no GCP access: synthetic GA4 data in local DuckDB, same SQL
journey-agent --demo build-models
journey-agent --demo run kpi_breakdown -p dimensions=channel
journey-agent --demo run funnel -p funnel_name=lead_funnel -p breakdown=device_category
journey-agent --demo run tech_friction
pytest                                   # 64 tests, all on synthetic data
```

To run it on your data:

1. **Edit `config/settings.yaml`.** Replace every `<PLACEHOLDER>`:
   - `bigquery.*`: the GA4 export project and dataset (`analytics_<property_id>`), the dataset where modelled tables are written, and the billing project.
   - `<FORM_SUBMIT_EVENT>`: the event your site fires on a successful form submit, e.g. `generate_lead` or `form_submit`.
   - `<SERVICE_PAGE_REGEX>` and `<FORM_PAGE_REGEX>`: the URL patterns for service pages and form pages.
   - Review `conversions`, `channel_grouping`, `page_grouping` and `funnels`.

   `journey-agent validate-config` lists anything still unreplaced.
2. **Authenticate to Google Cloud** with `gcloud auth application-default login`, or a service account with *BigQuery Job User* on the billing project, *BigQuery Data Viewer* on the GA4 dataset and *BigQuery Data Editor* on the model dataset.
3. **Check the SQL, then build.**
   ```bash
   journey-agent render-sql --model sessions --days 30     # read it, or dry-run it in the console
   journey-agent build-models --days 400                    # creates the 4 modelled tables
   ```
   Schedule `build-models` daily (cron, Cloud Scheduler, Airflow). Each run fully refreshes the rolling window, so sessions that cross midnight and multi-session journeys stay correct.
4. **Run analyses, or ask the agent.** Authenticate to the Claude API with `ant auth login`, or set `ANTHROPIC_API_KEY`.
   ```bash
   journey-agent run period_comparison -p dimension=channel
   journey-agent ask "Which countries have high traffic but a low submit rate, and why?"
   journey-agent chat
   journey-agent report --kind monthly        # also: friction, channels
   ```
   Reports are saved as markdown, with PNG charts, under `reports/`.

## What's inside

```
config/settings.yaml           all site-specific knowledge (placeholders to replace)
sql/_macros.sql                param extraction, KPI block, filters (shared by every query)
sql/models/                    events_flat, sessions, page_views, user_journeys
sql/analyses/                  one Jinja SQL template per analysis
sql/ml/                        feature, daily series and path queries for the Python models
src/journey_agent/
  config.py, sql_render.py     config loading, safe SQL rendering, channel/page CASE builders
  runner.py                    BigQuery runner (dry-run cost guard) and DuckDB runner (tests/demo)
  models.py                    builds the modelled tables
  analyses/                    plug-in analyses (KPIs, funnels, pages, friction, journeys)
  ml/                          Python models (propensity, timeseries, segmentation, attribution)
  agent/                       Claude agent: tools, prompts, loop
  synthetic.py                 GA4-shaped synthetic data with planted patterns for tests
docs/kpi_definitions.md        exact KPI definitions and the assumptions to confirm
docs/use_cases.md              what's built and what's ready to add next
docs/use_case_catalogue.md     full catalogue of 140 use cases (13 categories, P1 to P3)
```

The 27 analyses are listed in [docs/use_cases.md](docs/use_cases.md). The wider roadmap of 140 use cases, with value, GA4 fields, method and priority for each, is in [docs/use_case_catalogue.md](docs/use_case_catalogue.md).

## The agent

- It uses **Claude Opus 5.5** through the Anthropic Python SDK's Messages API, with adaptive thinking, an `effort` setting (`agent.effort`) and server-side refusal fallback (`fallbacks: "default"`).
- **The tool loop runs next to your data.** BigQuery credentials and the ML code stay on your machine or server, and only summarised result tables (at most `agent.max_rows_to_model` rows each) go to the model. Anthropic's Managed Agents could host the loop instead, but then your BigQuery access would have to live in a hosted sandbox. Keeping the loop local is the simpler and safer default for warehouse data.
- **Tools:**
  - `run_analysis` runs any catalog analysis. Its parameter schemas come from the registry.
  - `describe_data` returns the model tables' columns, the config and the date range.
  - `run_sql` runs read-only SELECTs on the modelled tables only, after a dry-run size check.
  - `make_chart` draws PNG charts.
  - `save_report` writes the markdown report.
- **The system prompt** carries your KPI definitions, the channel and page groups, the analysis catalog, and rules on sample size, significance, GA4 caveats and testable recommendations. It is prompt-cached.

## Adding a use case

Create a class anywhere under `src/journey_agent/analyses/` (or `ml/` for Python models). The CLI and the agent find it automatically.

```python
# src/journey_agent/analyses/content.py
from .base import Analysis, Param, date_params, register

@register
class ContentGaps(Analysis):
    name = "content_gaps"
    category = "Page performance"
    description = "High-traffic content pages with a low conversion index: candidates for stronger CTAs."
    template = "analyses/content_gaps.sql"          # Jinja SQL; use {{ model('page_views') }}

    def params(self, settings):
        return date_params() + [Param("min_views", "integer", "Minimum views.", default=200)]

    def postprocess(self, ctx, params, result):     # optional pandas / stats step
        result.df["gap"] = 1 - result.df["conversion_rate_after_view"] / result.df["conversion_rate_after_view"].max()
        return result
```

Templates get `start_date`, `end_date`, your params, `dims` (the whitelisted dimensions), and helpers: `model()`, `kpis()`, `session_filters()`, `channel_case()`, `page_group_case()`, plus the `|str`, `|regex`, `|date` and `|ident` quoting filters. Values never reach SQL unquoted. Add a line to `tests/test_pipeline.py::DEFAULT_RUNS` and the analysis is tested against synthetic data.

## Cost and safety

- Every BigQuery query is dry-run first and refused if it would scan more than `bigquery.max_bytes_billed` (50 GB by default). Jobs also set `maximum_bytes_billed`.
- Analyses read the partitioned and clustered modelled tables, not the nested export, so a typical question scans megabytes. Only `build-models` reads `events_*`, and it limits the read with `_TABLE_SUFFIX`.
- `run_sql` accepts only single SELECT statements on the four modelled tables.

## Limits to know

- `user_pseudo_id` is per browser and device. Cross-device journeys join up only if you send `user_id`.
- Consent mode and ad blockers hide part of the traffic. Rates are usually more reliable than absolute counts.
- The synthetic data proves the pipeline runs end to end. It does not validate the numbers on your site. After the first build, compare `kpi_breakdown` by channel with the GA4 UI for the same dates. Small differences are normal: GA4's UI uses modelled and thresholded data, and its sessions are counted differently around midnight.
