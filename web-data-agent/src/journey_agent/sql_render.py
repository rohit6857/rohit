"""Render the Jinja SQL templates in sql/ into BigQuery Standard SQL.

Every value that reaches SQL is either validated (dates, numbers, whitelisted
identifiers) or rendered through a quoting filter, so templates never splice
raw user text into a query.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any, Iterable

import jinja2

from .config import PROJECT_ROOT, Settings

SQL_DIR = PROJECT_ROOT / "sql"
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


# ----------------------------------------------------------------- quoting
def sql_str(value: Any) -> str:
    """BigQuery string literal with escaping."""
    s = str(value).replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    return f"'{s}'"


def sql_regex(pattern: str, case_insensitive: bool = True) -> str:
    """BigQuery raw-string regex literal (RE2)."""
    p = str(pattern).replace("'", "\\x27")
    if case_insensitive and not p.startswith("(?i)"):
        p = "(?i)" + p
    return f"r'{p}'"


def sql_date(value: Any) -> str:
    d = value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
    return f"DATE '{d.isoformat()}'"


def sql_ident(value: str) -> str:
    if not _IDENT_RE.match(str(value)):
        raise ValueError(f"Unsafe identifier: {value!r}")
    return str(value)


def sql_list(values: Iterable[Any]) -> str:
    vals = [sql_str(v) for v in values]
    return "(" + ", ".join(vals) + ")" if vals else "(NULL)"


# ---------------------------------------------------- rule -> SQL CASE builders
_CHANNEL_FIELDS = {
    "source": "src",
    "medium": "med",
    "campaign": "cmp",
    "referrer_host": "referrer_host",
}


def _channel_condition(cond: dict[str, Any]) -> str:
    parts = []
    for key, val in cond.items():
        if key == "gclid_present":
            parts.append("gclid_present" if val else "NOT gclid_present")
        elif key in _CHANNEL_FIELDS:
            col = _CHANNEL_FIELDS[key]
            parts.append(f"REGEXP_CONTAINS(IFNULL({col}, ''), {sql_regex(val)})")
        else:
            raise ValueError(f"Unknown channel rule field: {key}")
    return "(" + " AND ".join(parts) + ")" if parts else "FALSE"


def channel_case(settings: Settings) -> str:
    """CASE expression over columns src, med, cmp, gclid_present, referrer_host."""
    lines = ["CASE"]
    for rule in settings.get("channel_grouping.rules", []):
        if "when_any" in rule:
            cond = " OR ".join(_channel_condition(c) for c in rule["when_any"])
        else:
            cond = _channel_condition(rule.get("when", {}))
        lines.append(f"  WHEN {cond} THEN {sql_str(rule['channel'])}")
    lines.append(f"  ELSE {sql_str(settings.get('channel_grouping.default', 'Unassigned'))}")
    lines.append("END")
    return "\n".join(lines)


def page_group_case(settings: Settings, path_expr: str = "page_path") -> str:
    lines = ["CASE"]
    for rule in settings.get("page_grouping.rules", []):
        lines.append(
            f"  WHEN REGEXP_CONTAINS(IFNULL({path_expr}, ''), {sql_regex(rule['path_regex'])}) "
            f"THEN {sql_str(rule['group'])}"
        )
    lines.append(f"  ELSE {sql_str(settings.get('page_grouping.default', 'Other'))}")
    lines.append("END")
    return "\n".join(lines)


def step_condition(settings: Settings, step: dict[str, Any]) -> str:
    """SQL predicate on events_flat columns for one funnel step."""
    parts = []
    if step.get("event_name"):
        parts.append(f"event_name = {sql_str(step['event_name'])}")
    if step.get("page_group"):
        parts.append(f"event_name = 'page_view' AND page_group = {sql_str(step['page_group'])}")
    if step.get("page_regex"):
        parts.append(f"event_name = 'page_view' AND REGEXP_CONTAINS(IFNULL(page_path, ''), {sql_regex(step['page_regex'])})")
    if not parts:
        raise ValueError(f"Funnel step {step.get('name')} needs event_name, page_group or page_regex")
    return "(" + " AND ".join(parts) + ")"


# ------------------------------------------------------------------ renderer
class SqlRenderer:
    def __init__(self, settings: Settings, sql_dir: Path = SQL_DIR):
        self.settings = settings
        self.env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(sql_dir)),
            undefined=jinja2.StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
            autoescape=False,
        )
        self.env.filters.update(str=sql_str, regex=sql_regex, date=sql_date,
                                ident=sql_ident, list=sql_list)
        s = settings
        self.env.globals.update(
            cfg=s,
            engine=s.engine,
            model=s.model_table,
            channel_case=lambda: channel_case(s),
            page_group_case=lambda expr="page_path": page_group_case(s, expr),
            step_condition=lambda step: step_condition(s, step),
            sql_str=sql_str,
            sql_regex=sql_regex,
            sql_list=sql_list,
            conversions=s.conversions,
            primary_conversion=s.primary_conversion,
        )

    def render(self, template: str, **params: Any) -> str:
        sql = self.env.get_template(template).render(**params)
        return re.sub(r"\n{3,}", "\n\n", sql).strip() + "\n"

    def render_string(self, source: str, **params: Any) -> str:
        return self.env.from_string(source).render(**params)
