"""Configuration loading and validation.

All site-specific knowledge (tables, conversion events, channel rules, page
groups, funnels) lives in config/settings.yaml. Code never hard-codes it.
"""
from __future__ import annotations

import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.yaml"
PLACEHOLDER_RE = re.compile(r"<[A-Z0-9_]+>")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class ConfigError(ValueError):
    pass


@dataclass
class Settings:
    raw: dict[str, Any]
    path: Path
    engine: str = "bigquery"  # "bigquery" in production, "duckdb" in tests
    overrides: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ access
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def bq(self) -> dict[str, Any]:
        return self.raw["bigquery"]

    # --------------------------------------------------------------- table ids
    def source_wildcard(self) -> str:
        b = self.bq
        return f"`{b['source_project']}.{b['source_dataset']}.{b.get('source_table_prefix', 'events_')}*`"

    def model_table(self, name: str) -> str:
        if not _KEY_RE.match(name):
            raise ConfigError(f"Invalid model name: {name!r}")
        if self.engine == "duckdb":
            return name
        b = self.bq
        return f"`{b['model_project']}.{b['model_dataset']}.{name}`"

    # -------------------------------------------------------------- shortcuts
    @property
    def conversions(self) -> list[dict[str, Any]]:
        return list(self.get("conversions.events", []) or [])

    @property
    def primary_conversion(self) -> str:
        return self.get("conversions.primary") or (self.conversions[0]["key"] if self.conversions else "")

    @property
    def funnels(self) -> list[dict[str, Any]]:
        return list(self.get("funnels", []) or [])

    def funnel(self, name: str) -> dict[str, Any]:
        for f in self.funnels:
            if f["name"] == name:
                return f
        raise ConfigError(f"Unknown funnel {name!r}. Configured: {[f['name'] for f in self.funnels]}")

    @property
    def page_groups(self) -> list[str]:
        groups = [r["group"] for r in self.get("page_grouping.rules", [])]
        return groups + [self.get("page_grouping.default", "Other")]

    @property
    def channels(self) -> list[str]:
        chans = [r["channel"] for r in self.get("channel_grouping.rules", [])]
        return chans + [self.get("channel_grouping.default", "Unassigned")]

    # -------------------------------------------------------------- validation
    def unreplaced_placeholders(self) -> list[str]:
        found: list[str] = []

        def walk(node: Any, path: str) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, f"{path}.{k}" if path else str(k))
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, f"{path}[{i}]")
            elif isinstance(node, str) and PLACEHOLDER_RE.search(node):
                found.append(f"{path} = {node}")

        walk(self.raw, "")
        return found

    def validate(self, strict: bool = False) -> None:
        for section in ("bigquery", "conversions", "forms", "channel_grouping", "page_grouping"):
            if section not in self.raw:
                raise ConfigError(f"Missing config section: {section}")
        keys = [c["key"] for c in self.conversions]
        for k in keys:
            if not _KEY_RE.match(k):
                raise ConfigError(f"Conversion key {k!r} must be lower_snake_case")
        if len(set(keys)) != len(keys):
            raise ConfigError("Conversion keys must be unique")
        if self.primary_conversion and self.primary_conversion not in keys:
            raise ConfigError(f"conversions.primary={self.primary_conversion!r} is not a configured key")
        if self.get("forms.traffic_unit", "users") not in ("users", "sessions"):
            raise ConfigError("forms.traffic_unit must be 'users' or 'sessions'")
        for f in self.funnels:
            if f.get("scope", "session") not in ("session", "user"):
                raise ConfigError(f"Funnel {f['name']}: scope must be session or user")
            if len(f.get("steps", [])) < 2:
                raise ConfigError(f"Funnel {f['name']}: needs at least two steps")
        missing = self.unreplaced_placeholders()
        if missing:
            msg = "Config still has placeholders:\n  " + "\n  ".join(missing)
            if strict:
                raise ConfigError(msg)
            warnings.warn(msg, stacklevel=2)


def load_settings(path: str | os.PathLike | None = None, engine: str = "bigquery",
                  overrides: dict[str, Any] | None = None) -> Settings:
    p = Path(path or os.environ.get("JOURNEY_AGENT_CONFIG", DEFAULT_CONFIG_PATH))
    with open(p, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if overrides:
        raw = _deep_merge(raw, overrides)
    s = Settings(raw=raw, path=p, engine=engine, overrides=overrides or {})
    return s


def _deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out
