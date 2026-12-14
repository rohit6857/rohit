"""Tools the Claude agent can call. Each tool is a plain Python function with
a JSON schema; analyses from the registry are exposed through run_analysis,
so new use cases become available to the agent without touching this file."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..analyses.base import REGISTRY, Context, load_all
from ..config import PROJECT_ROOT
from ..models import MODELS
from ..runner import QueryRefused, assert_read_only


class ToolError(Exception):
    """Raised for bad tool input; the message goes back to Claude as is_error."""


def catalog_text(ctx: Context) -> str:
    """Analysis catalog for the system prompt: name, purpose and parameters."""
    load_all()
    by_cat: dict[str, list] = {}
    for a in REGISTRY.values():
        by_cat.setdefault(a.category, []).append(a)
    lines = []
    for cat in sorted(by_cat):
        lines.append(f"## {cat}")
        for a in sorted(by_cat[cat], key=lambda x: x.name):
            props = a.json_schema(ctx.settings)["properties"]
            ps = []
            for pname, sch in props.items():
                t = sch.get("type")
                if "enum" in sch:
                    t = "|".join(map(str, sch["enum"][:25]))
                elif t == "array" and "enum" in sch.get("items", {}):
                    t = "list of " + "|".join(sch["items"]["enum"])
                ps.append(f"{pname}: {t}")
            lines.append(f"- {a.name}: {a.description}\n  params: {'; '.join(ps) if ps else 'none'}")
    return "\n".join(lines)


class Toolbox:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.settings = ctx.settings
        load_all()
        self.max_rows = int(self.settings.get("agent.max_rows_to_model", 60))
        self.reports_dir = PROJECT_ROOT / self.settings.get("agent.reports_dir", "reports")
        self.handlers: dict[str, Callable[[dict], str]] = {
            "run_analysis": self.run_analysis,
            "describe_data": self.describe_data,
            "save_report": self.save_report,
            "make_chart": self.make_chart,
        }
        if self.settings.get("agent.allow_custom_sql", True):
            self.handlers["run_sql"] = self.run_sql

    # ----------------------------------------------------------- definitions
    def definitions(self) -> list[dict[str, Any]]:
        names = sorted(REGISTRY)
        tools = [
            {
                "name": "run_analysis",
                "description": (
                    "Run one analysis from the catalog in the system prompt against the GA4 data in BigQuery "
                    "(or a Python ML model). Returns a summary, notes and the top rows as CSV, plus a "
                    "result_id you can pass to make_chart. Prefer this over run_sql."),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "enum": names},
                        "params": {"type": "object", "description": "Parameters listed for that analysis in the catalog."},
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "describe_data",
                "description": ("Columns of the modelled tables, configured conversions, channels, page groups, "
                                "funnels and the date range available. Call it before writing SQL."),
                "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            },
            {
                "name": "save_report",
                "description": ("Save a finished markdown report (findings, evidence, recommendations) to the "
                                "reports folder and return its path."),
                "input_schema": {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "markdown": {"type": "string"}},
                    "required": ["title", "markdown"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "make_chart",
                "description": ("Draw a PNG chart from an earlier result (result_id) and save it next to the "
                                "reports. Returns a markdown image link to embed in a report."),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "result_id": {"type": "string"},
                        "table": {"type": "string", "description": "'result' or the name of an extra table.",
                                  "default": "result"},
                        "kind": {"type": "string", "enum": ["bar", "barh", "line"]},
                        "x": {"type": "string"},
                        "y": {"type": "array", "items": {"type": "string"}},
                        "title": {"type": "string"},
                        "series": {"type": "string", "description": "Optional column to pivot into one line/bar per value."},
                    },
                    "required": ["result_id", "kind", "x", "y", "title"],
                    "additionalProperties": False,
                },
            },
        ]
        if "run_sql" in self.handlers:
            tools.append({
                "name": "run_sql",
                "description": (
                    "Run a read-only BigQuery Standard SQL SELECT on the modelled tables (events_flat, sessions, "
                    "page_views, user_journeys) when no catalog analysis fits. Reference tables exactly as "
                    "describe_data names them. The query is dry-run first and refused if it is too large. "
                    "Always aggregate; at most max_rows rows come back."),
                "input_schema": {
                    "type": "object",
                    "properties": {"sql": {"type": "string"}, "purpose": {"type": "string"}},
                    "required": ["sql"],
                    "additionalProperties": False,
                },
            })
        return tools

    # --------------------------------------------------------------- dispatch
    def call(self, name: str, tool_input: dict[str, Any]) -> str:
        if name not in self.handlers:
            raise ToolError(f"Unknown tool {name}")
        if not isinstance(tool_input, dict):
            raise ToolError("Tool input must be a JSON object")
        return self.handlers[name](tool_input)

    # ------------------------------------------------------------------ tools
    def run_analysis(self, inp: dict[str, Any]) -> str:
        name = inp.get("name")
        if name not in REGISTRY:
            raise ToolError(f"Unknown analysis {name!r}. Choose from: {sorted(REGISTRY)}")
        params = inp.get("params") or {}
        try:
            result = REGISTRY[name].run(self.ctx, **params)
        except (ValueError, KeyError, QueryRefused) as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e
        rid = self.ctx.store(result)
        return f"result_id: {rid}\n" + result.to_llm(self.max_rows)

    def describe_data(self, _: dict[str, Any]) -> str:
        s = self.settings
        out: dict[str, Any] = {"tables": {}}
        for spec in MODELS:
            table = s.model_table(spec.name)
            try:
                df = self.ctx.runner.query(f"SELECT * FROM {table} LIMIT 0")
                out["tables"][table] = list(df.columns)
            except Exception as e:  # table may not be built yet
                out["tables"][table] = f"unavailable: {e}"
        try:
            rng = self.ctx.runner.query(
                f"SELECT MIN(session_date) AS first_date, MAX(session_date) AS last_date, COUNT(*) AS sessions "
                f"FROM {s.model_table('sessions')}")
            out["date_range"] = {k: str(v) for k, v in rng.iloc[0].items()}
        except Exception as e:
            out["date_range"] = f"unavailable: {e}"
        out["conversions"] = s.conversions
        out["primary_conversion"] = s.primary_conversion
        out["form_kpis"] = s.get("forms")
        out["channels"] = s.channels
        out["page_groups"] = s.page_groups
        out["funnels"] = s.funnels
        out["notes"] = [
            "session_key = user_pseudo_id.ga_session_id; converted = primary conversion in the session.",
            "DAYOFWEEK in BigQuery: 1 = Sunday ... 7 = Saturday.",
        ]
        return json.dumps(out, default=str, indent=1)

    def run_sql(self, inp: dict[str, Any]) -> str:
        sql = str(inp.get("sql", ""))
        try:
            assert_read_only(sql)
            self._check_tables(sql)
        except QueryRefused as e:
            raise ToolError(str(e)) from e
        if not re.search(r"\bLIMIT\s+\d+", sql, re.I):
            sql = sql.rstrip().rstrip(";") + f"\nLIMIT {self.max_rows * 5}"
        try:
            df = self.ctx.runner.query(sql)
        except QueryRefused as e:
            raise ToolError(str(e)) from e
        except Exception as e:
            raise ToolError(f"Query failed: {str(e)[:1500]}") from e
        from ..analyses.base import AnalysisResult

        res = AnalysisResult("run_sql", {"purpose": inp.get("purpose", "")}, df, sql=sql)
        rid = self.ctx.store(res)
        return f"result_id: {rid}\n" + res.to_llm(self.max_rows)

    def _check_tables(self, sql: str) -> None:
        """Only the modelled tables may be queried (never the raw export)."""
        import sqlglot
        from sqlglot import exp

        allowed = {spec.name for spec in MODELS}
        try:
            tree = sqlglot.parse_one(sql, read="bigquery")
        except Exception as e:
            raise QueryRefused(f"Could not parse SQL: {e}") from e
        ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
        b = self.settings.bq
        for t in tree.find_all(exp.Table):
            if t.name in ctes and not t.db:
                continue
            if t.name not in allowed:
                raise QueryRefused(f"Table {t.sql()} is not allowed. Use: {sorted(allowed)}")
            if self.settings.engine != "duckdb" and t.db and t.db != b["model_dataset"]:
                raise QueryRefused(f"Only the {b['model_dataset']} dataset may be queried.")

    def save_report(self, inp: dict[str, Any]) -> str:
        title = str(inp.get("title") or "report")
        md = str(inp.get("markdown") or "")
        if not md.strip():
            raise ToolError("markdown is empty")
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "report"
        path = self.reports_dir / f"{dt.date.today().isoformat()}_{slug}.md"
        path.write_text(md if md.lstrip().startswith("#") else f"# {title}\n\n{md}", encoding="utf-8")
        return f"saved: {path}"

    def make_chart(self, inp: dict[str, Any]) -> str:
        try:
            import matplotlib

            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError as e:
            raise ToolError("matplotlib is not installed (pip install matplotlib)") from e
        res = self.ctx.results.get(inp.get("result_id", ""))
        if res is None:
            raise ToolError(f"Unknown result_id. Known: {list(self.ctx.results)}")
        table = inp.get("table") or "result"
        df = res.df if table == "result" else res.extra.get(table)
        if df is None or df.empty:
            raise ToolError(f"Table {table!r} is empty or missing. Tables: ['result'] + {list(res.extra)}")
        x, ys, series = inp["x"], list(inp["y"]), inp.get("series")
        missing = [c for c in [x, *ys, *([series] if series else [])] if c not in df.columns]
        if missing:
            raise ToolError(f"Columns {missing} not in table. Columns: {list(df.columns)}")
        data = df.copy()
        if series:
            data = data.pivot_table(index=x, columns=series, values=ys[0], aggfunc="sum")
        else:
            data = data.set_index(x)[ys]
        data = data.head(40)
        fig, ax = plt.subplots(figsize=(10, 5.5))
        kind = inp["kind"]
        data.plot(kind=kind, ax=ax, legend=len(data.columns) > 1)
        ax.set_title(inp["title"])
        ax.grid(axis="y" if kind != "barh" else "x", alpha=0.3)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        fig.tight_layout()
        charts = self.reports_dir / "charts"
        charts.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", inp["title"].lower()).strip("-")[:50]
        path = charts / f"{slug}.png"
        fig.savefig(path, dpi=150)
        plt.close(fig)
        return f"![{inp['title']}](charts/{path.name})"
