"""Command line: ``cbam-extract FILE [FILE ...] --out results/ [--report report.json]``.

``--as-one`` treats all files as one document (two photos of one bill).
``--report`` also writes the batch report: missing bills, missing NCV / SEE, unassigned plants and
weighbridge mismatches across all files. ``--installations plants.json`` lists the plants (see
``batch.Installation``) so records are assigned to the right one.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .documents import DocType
from .pipeline import DEFAULT_REVIEW_THRESHOLD, Extractor


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cbam-extract", description=__doc__)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, help="Directory for one JSON result per file (default: print to stdout)")
    ap.add_argument("--doc-type", choices=[t.value for t in DocType if t != DocType.unknown],
                    help="Skip classification and treat every file as this type")
    ap.add_argument("--review-threshold", type=float, default=DEFAULT_REVIEW_THRESHOLD)
    ap.add_argument("--model", default=None, help="Extraction model (default claude-opus-5-5)")
    ap.add_argument("--classifier-model", default=None, help="Classification model (default claude-haiku-5-5)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--no-fallbacks", action="store_true", help="Do not route refusals to a fallback model")
    ap.add_argument("--as-one", action="store_true", help="Treat all files as pages of one document")
    ap.add_argument("--report", type=Path, help="Write the batch gap report (JSON) to this file")
    ap.add_argument("--installations", type=Path, help="JSON list of plants for assigning records")
    ap.add_argument("--period", nargs=2, metavar=("FROM", "TO"), help="Reporting months, e.g. 2026-01 2026-12")
    args = ap.parse_args(argv)

    from .llm import ClaudeBackend

    kw = {"effort": args.effort, "use_fallbacks": not args.no_fallbacks}
    if args.model:
        kw["extraction_model"] = args.model
    if args.classifier_model:
        kw["classifier_model"] = args.classifier_model
    extractor = Extractor(ClaudeBackend(**kw), review_threshold=args.review_threshold)

    from .batch import Installation, assign_installations, find_gaps

    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    installations = [Installation.model_validate(i) for i in json.loads(args.installations.read_text())] \
        if args.installations else []
    items = [args.files] if args.as_one else [[p] for p in args.files]
    worst = 0
    results = []
    for paths in items:
        result = extractor.extract(paths, doc_type=args.doc_type)
        results.append(result)
        payload = result.model_dump_json(indent=2)
        if args.out:
            (args.out / f"{paths[0].stem}.json").write_text(payload)
        elif not args.report:
            print(payload)
        kind = result.classification.doc_type.value if result.classification else "-"
        summary = f"{result.file_name}: {result.status} ({kind}, {len(result.records)} records"
        summary += f", {len(result.fields_needing_review)} fields to review)"
        print(summary, file=sys.stderr)
        for reason in result.review_reasons:
            print(f"  - {reason}", file=sys.stderr)
        if result.status in ("failed", "unsupported"):
            worst = max(worst, 2)
        elif result.status != "auto_accepted":
            worst = max(worst, 1)
    if args.report:
        from .batch import BatchReport

        assign_installations([r for d in results for r in d.records], installations)
        gaps, first, last = find_gaps(results, installations, tuple(args.period) if args.period else None)
        report = BatchReport(documents=results, gaps=gaps, period_from=first, period_to=last)
        args.report.write_text(report.model_dump_json(indent=2))
        print(report.summary(), file=sys.stderr)
        if any(g.severity == "error" for g in gaps):
            worst = max(worst, 1)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
