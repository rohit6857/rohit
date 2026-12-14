"""Synthetic GA4 export generator.

Produces data in the GA4 BigQuery export shape (nested event_params, device,
geo, collected_traffic_source, ecommerce) so the whole pipeline can be run
and tested without access to the real project. Planted patterns, which tests
check the analyses can find:
  * Paid Search and Email convert best, Display worst.
  * Safari on mobile has a broken form: far lower submit rate.
  * Returning users convert more than new users.
  * /services/translation has a high quick-exit rate.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import tempfile
from pathlib import Path

CHANNEL_SOURCES = [
    # (weight, source, medium, campaign, gclid, referrer, conv_mult)
    (0.22, "google", "organic", None, False, "https://www.google.com/", 1.0),
    (0.15, "google", "cpc", "brand_search", True, "https://www.google.com/", 1.8),
    (0.05, "bing", "cpc", "generic_search", False, "https://www.bing.com/", 1.4),
    (0.18, None, None, None, False, None, 1.1),  # direct
    (0.07, "linkedin", "paid_social", "li_awareness", False, "https://www.linkedin.com/", 0.7),
    (0.05, "facebook", "social", None, False, "https://m.facebook.com/", 0.6),
    (0.06, "newsletter", "email", "dec_newsletter", False, None, 1.7),
    (0.06, "partner-site.org", "referral", None, False, "https://partner-site.org/blog", 1.0),
    (0.06, "gdn", "display", "remarketing", False, None, 0.4),
    (0.04, "chatgpt.com", "referral", None, False, "https://chatgpt.com/", 1.3),
    (0.06, None, None, None, False, "https://www.duckduckgo.com/", 0.9),  # referral w/o utm
]
COUNTRIES = [("India", 0.30, 0.8), ("United States", 0.20, 1.3), ("United Kingdom", 0.10, 1.2),
             ("Japan", 0.10, 1.0), ("China", 0.10, 0.7), ("Brazil", 0.08, 0.9),
             ("Saudi Arabia", 0.06, 1.1), ("Germany", 0.06, 1.0)]
DEVICES = [("desktop", "Windows", "Chrome", 0.40), ("desktop", "Macintosh", "Safari", 0.10),
           ("mobile", "Android", "Chrome", 0.28), ("mobile", "iOS", "Safari", 0.17),
           ("tablet", "iOS", "Safari", 0.05)]
PAGES = {
    "/": "Home | Example",
    "/services/editing": "Editing Services",
    "/services/translation": "Translation Services",
    "/services/publication-support": "Publication Support",
    "/pricing": "Pricing",
    "/get-a-quote": "Get a Quote",
    "/contact": "Contact Us",
    "/thank-you": "Thank you",
    "/blog/how-to-write-an-abstract": "How to write an abstract",
    "/blog/choosing-a-journal": "Choosing a journal",
    "/about": "About us",
    "/old-offer": "Page not found",
}
HOST = "https://www.example.com"


def _pick(rng: random.Random, items, weight_idx):
    return rng.choices(items, weights=[i[weight_idx] for i in items], k=1)[0]


def _param(key, value):
    v = {"string_value": None, "int_value": None, "float_value": None, "double_value": None}
    if isinstance(value, bool):
        v["string_value"] = "1" if value else "0"
    elif isinstance(value, int):
        v["int_value"] = value
    elif isinstance(value, float):
        v["double_value"] = value
    else:
        v["string_value"] = value
    return {"key": key, "value": v}


def generate_events(n_users: int = 3000, start: dt.date = dt.date(2026, 9, 1), days: int = 90,
                    seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    for u in range(n_users):
        uid = f"{rng.randint(10**8, 10**9)}.{rng.randint(10**8, 10**9)}"
        country, _, c_mult = _pick(rng, COUNTRIES, 1)
        dev_cat, os_, browser, _ = _pick(rng, DEVICES, 3)
        n_sessions = 1 + min(int(rng.expovariate(0.9)), 6)
        first_day = rng.randrange(days)
        day = first_day
        converted_user = False
        for s_idx in range(1, n_sessions + 1):
            if day >= days:
                break
            date = start + dt.timedelta(days=day)
            ts = int(dt.datetime(date.year, date.month, date.day, rng.randrange(24), rng.randrange(60),
                                 tzinfo=dt.timezone.utc).timestamp() * 1_000_000)
            sid = int(ts // 1_000_000)
            w, src, med, cmp, gclid, ref, ch_mult = _pick(rng, CHANNEL_SOURCES, 0)
            # session path
            entry = rng.choices(["/", "/services/editing", "/services/translation",
                                 "/blog/how-to-write-an-abstract", "/blog/choosing-a-journal",
                                 "/pricing", "/old-offer"],
                                weights=[30, 15, 12, 18, 10, 8, 3 if s_idx == 1 else 0.5])[0]
            path = [entry]
            p_continue = 0.55 + (0.1 if s_idx > 1 else 0)
            while len(path) < 8 and rng.random() < p_continue:
                cur = path[-1]
                if cur == "/":
                    nxt = rng.choice(["/services/editing", "/services/translation",
                                      "/services/publication-support", "/pricing", "/about", "/blog/choosing-a-journal"])
                elif cur.startswith("/services"):
                    nxt = rng.choices(["/get-a-quote", "/pricing", "/", "/services/editing", cur],
                                      weights=[35, 25, 15, 15, 10])[0]
                elif cur == "/pricing":
                    nxt = rng.choices(["/get-a-quote", "/contact", "/services/editing"], weights=[50, 20, 30])[0]
                elif cur.startswith("/blog"):
                    nxt = rng.choice(["/services/editing", "/", "/blog/choosing-a-journal"])
                else:
                    nxt = rng.choice(["/", "/services/editing", "/contact"])
                path.append(nxt)
                p_continue *= 0.85
            safari_mobile = browser == "Safari" and dev_cat == "mobile"
            base = 0.30 * ch_mult * c_mult * (1.4 if s_idx > 1 else 1.0)
            submit_p = min(base * (0.15 if safari_mobile else 1.0), 0.95)
            events: list[tuple[str, dict]] = []
            t = ts
            first_evt = True
            for i, page in enumerate(path):
                loc = HOST + page + ("?utm_source=x" if (i == 0 and src and rng.random() < 0.1) else "")
                eng_ms = int(rng.expovariate(1 / (6000 if page == "/services/translation" else 25000)))
                common = {"page_location": loc, "page_title": PAGES[page]}
                if i == 0:
                    if s_idx == 1:
                        events.append(("first_visit", {**common}))
                    events.append(("session_start", {**common}))
                events.append(("page_view", {**common, "entrances": 1} if i == 0 else common))
                if rng.random() < 0.45:
                    events.append(("scroll", {**common, "percent_scrolled": 90}))
                if rng.random() < 0.3:
                    events.append(("click", {**common, "link_url": "https://other.com", "outbound": "true"}))
                if page in ("/get-a-quote", "/contact"):
                    events.append(("form_start", {**common, "form_id": "quote" if page == "/get-a-quote" else "contact"}))
                    if rng.random() < submit_p:
                        events.append(("form_submit", {**common, "form_id": "quote" if page == "/get-a-quote" else "contact"}))
                        converted_user = True
                        if rng.random() < 0.3:
                            events.append(("purchase", {**common, "value": round(rng.uniform(50, 900), 2)}))
                events.append(("user_engagement", {**common, "engagement_time_msec": eng_ms}))
                for name, params in events:
                    t += rng.randint(1, 4) * 1_000_000
                    p = [_param("ga_session_id", sid), _param("ga_session_number", s_idx),
                         _param("session_engaged", "1" if len(path) > 1 or eng_ms > 10000 else "0")]
                    if first_evt and ref:
                        p.append(_param("page_referrer", ref))
                    p += [_param(k, v) for k, v in params.items()]
                    rows.append({
                        "event_date": date.strftime("%Y%m%d"),
                        "event_timestamp": t,
                        "event_name": name,
                        "event_params": p,
                        "user_pseudo_id": uid,
                        "user_id": None,
                        "device": {"category": dev_cat, "operating_system": os_, "language": "en-us",
                                   "web_info": {"browser": browser}},
                        "geo": {"country": country, "region": None, "city": None},
                        "collected_traffic_source": ({"manual_source": src, "manual_medium": med,
                                                      "manual_campaign_name": cmp,
                                                      "gclid": "abc" if gclid else None, "dclid": None}
                                                     if first_evt and (src or gclid) else None),
                        "ecommerce": {"purchase_revenue": params.get("value") if name == "purchase" else None},
                        "_TABLE_SUFFIX": date.strftime("%Y%m%d"),
                    })
                    first_evt = False
                events = []
            day += 1 + int(rng.expovariate(1 / 7))
            if converted_user and rng.random() < 0.7:
                break
    return rows


GA4_DUCKDB_COLUMNS = {
    "event_date": "VARCHAR",
    "event_timestamp": "BIGINT",
    "event_name": "VARCHAR",
    "event_params": "STRUCT(key VARCHAR, value STRUCT(string_value VARCHAR, int_value BIGINT, "
                    "float_value DOUBLE, double_value DOUBLE))[]",
    "user_pseudo_id": "VARCHAR",
    "user_id": "VARCHAR",
    "device": "STRUCT(category VARCHAR, operating_system VARCHAR, language VARCHAR, "
              "web_info STRUCT(browser VARCHAR))",
    "geo": "STRUCT(country VARCHAR, region VARCHAR, city VARCHAR)",
    "collected_traffic_source": "STRUCT(manual_source VARCHAR, manual_medium VARCHAR, "
                                "manual_campaign_name VARCHAR, gclid VARCHAR, dclid VARCHAR)",
    "ecommerce": "STRUCT(purchase_revenue DOUBLE)",
    "_TABLE_SUFFIX": "VARCHAR",
}


def load_into_duckdb(con, rows: list[dict]) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
        path = fh.name
    cols = ", ".join(f"'{k}': '{v}'" for k, v in GA4_DUCKDB_COLUMNS.items())
    con.execute(f"CREATE OR REPLACE TABLE ga4_events AS SELECT * FROM read_json('{path}', columns={{{cols}}}, format='newline_delimited')")
    Path(path).unlink(missing_ok=True)


# Placeholder replacements used for the demo and tests.
DEMO_OVERRIDES = {
    "conversions": {"primary": "form_submit", "events": [
        {"key": "form_submit", "event_name": "form_submit", "value_param": None},
        {"key": "purchase", "event_name": "purchase", "value_param": "value"}]},
    "forms": {"start_events": ["form_start"], "start_page_regex": None, "submit_events": ["form_submit"],
              "form_id_param": "form_id", "traffic_unit": "users"},
    "page_grouping": {"strip_query_string": True, "default": "Other",
                      "not_found_title_regex": "page not found|404",
                      "rules": [
                          {"group": "Home", "path_regex": "^/?$"},
                          {"group": "Service", "path_regex": "^/services/"},
                          {"group": "Pricing", "path_regex": "^/pricing"},
                          {"group": "Form", "path_regex": "^/(get-a-quote|contact)"},
                          {"group": "Thank You", "path_regex": "thank-?you"},
                          {"group": "Blog", "path_regex": "^/blog"},
                          {"group": "About", "path_regex": "^/about"}]},
    "funnels": [
        {"name": "lead_funnel", "scope": "session", "steps": [
            {"name": "Landed", "event_name": "session_start"},
            {"name": "Viewed service page", "page_group": "Service"},
            {"name": "Viewed form page", "page_group": "Form"},
            {"name": "Started form", "event_name": "form_start"},
            {"name": "Submitted form", "event_name": "form_submit"}]},
        {"name": "home_to_lead", "scope": "user", "steps": [
            {"name": "Home page", "page_group": "Home"},
            {"name": "Service page", "page_group": "Service"},
            {"name": "Form submit", "event_name": "form_submit"}]}],
    "ml": {"feature_window_days": 45, "label_window_days": 30, "min_training_rows": 200,
           "random_state": 42, "write_scores_to_bigquery": False, "output_dir": "reports/models"},
}
