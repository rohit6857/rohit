"""Command line: journey-agent <command>.

  journey-agent validate-config
  journey-agent render-sql --model sessions          # print SQL to inspect or dry-run
  journey-agent build-models --days 400              # (re)build modelled tables in BigQuery
  journey-agent list-analyses
  journey-agent run kpi_breakdown -p dimensions=channel,country -p filters='{"device_category":"mobile"}'
  journey-agent ask "Why did form submits drop last month?"
  journey-agent chat
  journey-agent report --kind monthly

Add --demo to any command to use synthetic GA4 data in a local DuckDB file
instead of BigQuery (no GCP access needed).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import warnings
from pathlib import Path

from .config import PROJECT_ROOT, load_settings

DEMO_DB = PROJECT_ROOT / "reports" / "demo.duckdb"


def _context(args):
    from .analyses.base import Context
    from .runner import BigQueryRunner, DuckDBRunner

    if args.demo:
        import duckdb

        from .synthetic import DEMO_OVERRIDES

        settings = load_settings(args.config, engine="duckdb", overrides=DEMO_OVERRIDES)
        DEMO_DB.parent.mkdir(parents=True, exist_ok=True)
        runner = DuckDBRunner(settings, duckdb.connect(str(DEMO_DB)))
    else:
        settings = load_settings(args.config)
        settings.validate(strict=True)
        runner = BigQueryRunner(settings)
    return Context(settings, runner)


def _parse_value(v: str):
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return v.split(",") if "," in v else v


def cmd_validate(args):
    s = load_settings(args.config)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        s.validate()
    for x in w:
        print(f"WARNING: {x.message}")
    print("Config structure OK." + ("" if not w else " Replace the placeholders above before running on BigQuery."))


def cmd_render_sql(args):
    from .models import render_models

    s = load_settings(args.config)
    end = dt.date.fromisoformat(args.end) if args.end else dt.date.today() - dt.timedelta(days=1)
    start = dt.date.fromisoformat(args.start) if args.start else end - dt.timedelta(days=args.days - 1)
    for name, sql in render_models(s, start, end, [args.model] if args.model else None).items():
        print(f"-- ===== {name} =====\n{sql}\n")


def cmd_build(args):
    from .models import build_models

    ctx = _context(args)
    if args.demo:
        from .synthetic import generate_events, load_into_duckdb

        rows = generate_events(n_users=args.demo_users)
        load_into_duckdb(ctx.runner.con, rows)
        start, end = dt.date(2026, 9, 1), dt.date(2026, 11, 29)
        print(f"Loaded {len(rows):,} synthetic GA4 events into {DEMO_DB}")
    else:
        end = dt.date.fromisoformat(args.end) if args.end else dt.date.today() - dt.timedelta(days=1)
        start = dt.date.fromisoformat(args.start) if args.start else end - dt.timedelta(days=args.days - 1)
    built = build_models(ctx.settings, ctx.runner, start, end)
    print(f"Built {', '.join(built)} for {start} to {end}")


def cmd_list(args):
    from .analyses.base import load_all

    s = load_settings(args.config)
    reg = load_all()
    cat = None
    for a in sorted(reg.values(), key=lambda a: (a.category, a.name)):
        if a.category != cat:
            cat = a.category
            print(f"\n{cat}")
        params = ", ".join(a.json_schema(s)["properties"])
        print(f"  {a.name:24s} {a.description[:110]}{'...' if len(a.description) > 110 else ''}")
        print(f"  {'':24s} params: {params or 'none'}")


def cmd_run(args):
    from .analyses.base import get_analysis

    ctx = _context(args)
    params = {}
    for p in args.param or []:
        k, _, v = p.partition("=")
        params[k] = _parse_value(v)
    res = get_analysis(args.analysis).run(ctx, **params)
    if args.sql and res.sql:
        print(res.sql)
    print(res.to_llm(args.rows))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        res.df.to_csv(args.out, index=False)
        print(f"wrote {args.out}")


def _agent(args):
    from .agent.agent import JourneyAgent

    def show(kind, payload):
        if kind == "tool_call":
            print(f"  -> {payload['name']} {json.dumps(payload['input'], default=str)[:200]}", file=sys.stderr)
        elif kind == "tool_result" and not payload.get("ok"):
            print(f"  !! {payload.get('error', '')[:200]}", file=sys.stderr)

    return JourneyAgent(_context(args), on_event=show)


def cmd_ask(args):
    agent = _agent(args)
    print(agent.ask(args.question).text)


def cmd_chat(args):
    agent = _agent(args)
    print("Ask about your website data. Ctrl-D to quit.")
    while True:
        try:
            q = input("\nyou> ").strip()
        except EOFError:
            break
        if q:
            print("\nagent> " + agent.ask(q).text)


def cmd_report(args):
    agent = _agent(args)
    res = agent.report(args.kind, args.start, args.end)
    print(res.text)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="journey-agent", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="Path to settings.yaml")
    ap.add_argument("--demo", action="store_true", help="Use synthetic data in local DuckDB")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate-config").set_defaults(fn=cmd_validate)

    p = sub.add_parser("render-sql")
    p.add_argument("--model")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--days", type=int, default=400)
    p.set_defaults(fn=cmd_render_sql)

    p = sub.add_parser("build-models")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--days", type=int, default=400)
    p.add_argument("--demo-users", type=int, default=4000)
    p.set_defaults(fn=cmd_build)

    sub.add_parser("list-analyses").set_defaults(fn=cmd_list)

    p = sub.add_parser("run")
    p.add_argument("analysis")
    p.add_argument("-p", "--param", action="append", help="name=value (JSON or comma list)")
    p.add_argument("--rows", type=int, default=40)
    p.add_argument("--sql", action="store_true", help="Print the SQL")
    p.add_argument("--out", help="Write the main table to CSV")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("ask")
    p.add_argument("question")
    p.set_defaults(fn=cmd_ask)

    sub.add_parser("chat").set_defaults(fn=cmd_chat)

    p = sub.add_parser("report")
    p.add_argument("--kind", default="monthly", choices=["monthly", "friction", "channels"])
    p.add_argument("--start")
    p.add_argument("--end")
    p.set_defaults(fn=cmd_report)

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    args.fn(args)


if __name__ == "__main__":
    main()
