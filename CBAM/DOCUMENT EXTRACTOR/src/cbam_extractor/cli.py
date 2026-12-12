"""Command line: ``cbam-extract FILE [FILE ...] --out results/``."""

from __future__ import annotations

import argparse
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
    args = ap.parse_args(argv)

    from .llm import ClaudeBackend

    kw = {"effort": args.effort, "use_fallbacks": not args.no_fallbacks}
    if args.model:
        kw["extraction_model"] = args.model
    if args.classifier_model:
        kw["classifier_model"] = args.classifier_model
    extractor = Extractor(ClaudeBackend(**kw), review_threshold=args.review_threshold)

    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    worst = 0
    for path in args.files:
        result = extractor.extract(path, doc_type=args.doc_type)
        payload = result.model_dump_json(indent=2)
        if args.out:
            (args.out / f"{path.stem}.json").write_text(payload)
        else:
            print(payload)
        kind = result.classification.doc_type.value if result.classification else "-"
        summary = f"{path.name}: {result.status} ({kind}, {len(result.records)} records"
        summary += f", {len(result.fields_needing_review)} fields to review)"
        print(summary, file=sys.stderr)
        for reason in result.review_reasons:
            print(f"  - {reason}", file=sys.stderr)
        if result.status in ("failed", "unsupported"):
            worst = max(worst, 2)
        elif result.status != "auto_accepted":
            worst = max(worst, 1)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
