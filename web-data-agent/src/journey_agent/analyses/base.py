"""Analysis plug-in framework.

An analysis is a class registered with @register. It declares typed params
(which become the JSON schema of the agent's tool), a SQL template and/or a
Python step, and returns an AnalysisResult. To add a use case, drop a new
class in any module under journey_agent/analyses/ (and its SQL under
sql/analyses/); the CLI and the agent pick it up automatically.
"""
from __future__ import annotations

import datetime as dt
import io
import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Callable, ClassVar

import numpy as np
import pandas as pd

from ..config import Settings
from ..runner import QueryRunner
from ..sql_render import SqlRenderer

# Dimensions an analysis may group or filter the sessions model by. Keys are
# what the agent and CLI pass; values are SQL expressions on `sessions`.
SESSION_DIMENSIONS: dict[str, str] = {
    "date": "session_date",
    "week": "DATE_TRUNC(session_date, WEEK(MONDAY))",
    "month": "DATE_TRUNC(session_date, MONTH)",
    "channel": "channel",
    "source": "source",
    "medium": "medium",
    "source_medium": "source_medium",
    "campaign": "campaign",
    "country": "country",
    "region": "region",
    "city": "city",
    "device_category": "device_category",
    "browser": "browser",
    "operating_system": "operating_system",
    "language": "language",
    "user_type": "user_type",
    "landing_page": "landing_page",
    "landing_page_group": "landing_page_group",
    "exit_page_group": "exit_page_group",
    "day_of_week": "day_of_week",
    "hour_of_day": "hour_of_day",
}
FILTERABLE = [k for k in SESSION_DIMENSIONS if k not in ("week", "month")]


@dataclass
class Param:
    name: str
    type: str  # string | integer | number | boolean | date | array | object
    description: str
    default: Any = None
    enum: list[Any] | Callable[[Settings], list[Any]] | None = None
    items_enum: list[Any] | Callable[[Settings], list[Any]] | None = None
    required: bool = False

    def json_schema(self, settings: Settings) -> dict[str, Any]:
        t = {"date": "string", "object": "object"}.get(self.type, self.type)
        sch: dict[str, Any] = {"type": t, "description": self.description}
        if self.type == "date":
            sch["format"] = "date"
            sch["description"] += " (YYYY-MM-DD)"
        enum = self.enum(settings) if callable(self.enum) else self.enum
        if enum:
            sch["enum"] = enum
        if self.type == "array":
            items_enum = self.items_enum(settings) if callable(self.items_enum) else self.items_enum
            sch["items"] = {"type": "string", **({"enum": items_enum} if items_enum else {})}
        if self.type == "object":
            sch["additionalProperties"] = {"type": "string"}
        if self.default is not None:
            sch["description"] += f" Default: {json.dumps(self.default, default=str)}."
        return sch

    def coerce(self, value: Any, settings: Settings) -> Any:
        if value is None:
            if self.required:
                raise ValueError(f"Parameter {self.name} is required")
            return self.default
        if self.type == "date":
            return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))
        if self.type == "integer":
            value = int(value)
        elif self.type == "number":
            value = float(value)
        elif self.type == "boolean":
            value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes")
        elif self.type == "array":
            value = [value] if isinstance(value, str) else list(value)
            allowed = self.items_enum(settings) if callable(self.items_enum) else self.items_enum
            if allowed:
                bad = [v for v in value if v not in allowed]
                if bad:
                    raise ValueError(f"{self.name}: {bad} not in {allowed}")
        elif self.type == "object":
            value = dict(value)
        enum = self.enum(settings) if callable(self.enum) else self.enum
        if enum and value not in enum:
            raise ValueError(f"{self.name}={value!r} not in {enum}")
        return value


def date_params() -> list[Param]:
    return [
        Param("start_date", "date", "First day of the analysis window. Defaults to lookback_days before end_date."),
        Param("end_date", "date", "Last day of the analysis window. Defaults to the latest date in the data."),
    ]


def filters_param() -> Param:
    return Param("filters", "object",
                 "Optional equality filters on session dimensions, e.g. {\"channel\": \"Paid Search\", "
                 f"\"country\": \"India\"}}. Allowed keys: {', '.join(FILTERABLE)}.", default={})


@dataclass
class AnalysisResult:
    name: str
    params: dict[str, Any]
    df: pd.DataFrame
    summary: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    sql: str | None = None
    extra: dict[str, pd.DataFrame] = field(default_factory=dict)

    def to_llm(self, max_rows: int = 60) -> str:
        """Compact text for the model: summary, notes, then CSV of the top rows."""
        buf = io.StringIO()
        buf.write(f"analysis: {self.name}\nparams: {json.dumps(self.params, default=str)}\n")
        if self.summary:
            buf.write("summary: " + json.dumps(_jsonable(self.summary), default=str) + "\n")
        for n in self.notes:
            buf.write(f"note: {n}\n")
        frames = {"result": self.df, **self.extra}
        for label, df in frames.items():
            buf.write(f"\n[{label}] {len(df)} rows" + (f", first {max_rows} shown" if len(df) > max_rows else "") + "\n")
            buf.write(_round(df.head(max_rows)).to_csv(index=False))
        return buf.getvalue()


def _round(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.select_dtypes(include=[np.floating]).columns:
        out[c] = out[c].round(4)
    return out


def _jsonable(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else round(float(o), 4)
    return o


class Context:
    """What every analysis gets: settings, a query runner and the renderer."""

    def __init__(self, settings: Settings, runner: QueryRunner):
        self.settings = settings
        self.runner = runner
        self.renderer = SqlRenderer(settings)
        self._max_date: dt.date | None = None
        self.results: dict[str, AnalysisResult] = {}
        self._counter = itertools.count(1)

    def latest_date(self) -> dt.date:
        if self._max_date is None:
            df = self.runner.query(f"SELECT MAX(session_date) AS d FROM {self.settings.model_table('sessions')}")
            d = df["d"].iloc[0]
            self._max_date = pd.Timestamp(d).date() if pd.notna(d) else dt.date.today() - dt.timedelta(days=1)
        return self._max_date

    def window(self, params: dict[str, Any]) -> tuple[dt.date, dt.date]:
        end = params.get("end_date") or self.latest_date()
        start = params.get("start_date") or end - dt.timedelta(days=int(self.settings.get("defaults.lookback_days", 90)) - 1)
        if start > end:
            raise ValueError("start_date is after end_date")
        params["start_date"], params["end_date"] = start, end
        return start, end

    def store(self, result: AnalysisResult) -> str:
        rid = f"r{next(self._counter)}"
        self.results[rid] = result
        return rid


class Analysis:
    name: ClassVar[str]
    category: ClassVar[str] = "General"
    description: ClassVar[str]
    template: ClassVar[str | None] = None
    uses_window: ClassVar[bool] = True

    def params(self, settings: Settings) -> list[Param]:
        return date_params() if self.uses_window else []

    # ---------------------------------------------------------------- schema
    def json_schema(self, settings: Settings) -> dict[str, Any]:
        ps = self.params(settings)
        return {"type": "object",
                "properties": {p.name: p.json_schema(settings) for p in ps},
                "required": [p.name for p in ps if p.required]}

    def coerce(self, raw: dict[str, Any], settings: Settings) -> dict[str, Any]:
        ps = {p.name: p for p in self.params(settings)}
        unknown = set(raw) - set(ps)
        if unknown:
            raise ValueError(f"Unknown parameters for {self.name}: {sorted(unknown)}")
        out = {name: p.coerce(raw.get(name), settings) for name, p in ps.items()}
        if "filters" in out:
            bad = set(out["filters"] or {}) - set(FILTERABLE)
            if bad:
                raise ValueError(f"Filter keys {sorted(bad)} not allowed. Use: {FILTERABLE}")
        return out

    # ------------------------------------------------------------------- run
    def run(self, ctx: Context, **raw: Any) -> AnalysisResult:
        params = self.coerce(raw, ctx.settings)
        if self.uses_window:
            ctx.window(params)
        sql = None
        df = pd.DataFrame()
        if self.template:
            sql = ctx.renderer.render(self.template, **self.template_vars(ctx, params))
            df = ctx.runner.query(sql)
        result = AnalysisResult(self.name, _jsonable_params(params), df, sql=sql)
        return self.postprocess(ctx, params, result)

    def template_vars(self, ctx: Context, params: dict[str, Any]) -> dict[str, Any]:
        v = dict(params)
        v["dims"] = SESSION_DIMENSIONS
        v["min_rate_base"] = ctx.settings.get("defaults.min_sessions_for_rates", 100)
        return v

    def postprocess(self, ctx: Context, params: dict[str, Any], result: AnalysisResult) -> AnalysisResult:
        return result


def _jsonable_params(p: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in p.items()}


REGISTRY: dict[str, Analysis] = {}


def register(cls: type[Analysis]) -> type[Analysis]:
    if cls.name in REGISTRY:
        raise ValueError(f"Duplicate analysis name {cls.name}")
    REGISTRY[cls.name] = cls()
    return cls


def get_analysis(name: str) -> Analysis:
    load_all()
    if name not in REGISTRY:
        raise KeyError(f"Unknown analysis {name!r}. Available: {sorted(REGISTRY)}")
    return REGISTRY[name]


def load_all() -> dict[str, Analysis]:
    """Import every module in the analyses and ml packages so they register."""
    import importlib
    import pkgutil

    from .. import analyses as pkg_a
    from .. import ml as pkg_m

    for pkg in (pkg_a, pkg_m):
        for mod in pkgutil.iter_modules(pkg.__path__):
            if not mod.name.startswith("_") and mod.name != "base":
                importlib.import_module(f"{pkg.__name__}.{mod.name}")
    return REGISTRY
