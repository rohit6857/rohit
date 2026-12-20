"""energy-scan: bills in, savings report out.

    energy-scan bills/*.pdf --site site.json --out report/
    energy-scan results/*.json            # cbam-extract output, no API call
    energy-scan bills.csv                  # bills typed into a sheet (the first scans, done by hand)

Exit code 0 when the report can be sent, 1 when something in it needs a person's check, 2 on an error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ingest import from_csv, from_evidence
from .model import Site
from .report import write_all
from .scan import scan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="energy-scan", description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+", help="bill PDFs / photos, cbam-extract JSON results, or a CSV of typed bills")
    ap.add_argument("--site", help="site settings JSON (name, industry general/piu, sector, production, dg)")
    ap.add_argument("--out", default="results", help="folder for energy_scan.md / .pdf / .json")
    ap.add_argument("--name", help="factory name for the report")
    ap.add_argument("--target-pf", type=float, help="target power factor (default 0.98)")
    ap.add_argument("--save-extractions", action="store_true",
                    help="also write each bill's extraction JSON next to the report (reuse it with no API call)")
    a = ap.parse_args(argv)

    site = Site.model_validate(json.loads(Path(a.site).read_text())) if a.site else Site()
    if a.name:
        site.name = a.name
    if a.target_pf:
        site.target_power_factor = a.target_pf

    bills, skipped = [], []
    to_extract = []
    for f in map(Path, a.files):
        if f.suffix.lower() == ".csv":
            bills += from_csv(f)
        elif f.suffix.lower() == ".json":
            b = from_evidence(f)
            (bills.append(b) if b else skipped.append(f"{f.name}: not an electricity bill extraction"))
        else:
            to_extract.append(f)
    if to_extract:
        try:
            from cbam_extractor import Extractor
        except ImportError:
            print("Reading bill PDFs and photos needs the extractor: pip install -e '../DOCUMENT EXTRACTOR'",
                  file=sys.stderr)
            return 2
        ex = Extractor()
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        for f in to_extract:
            doc = ex.extract(f, doc_type="electricity_bill")
            if a.save_extractions:
                (out / f"{f.stem}.extraction.json").write_text(doc.model_dump_json(indent=2))
            b = from_evidence(doc)
            if b:
                bills.append(b)
                print(f"{f.name}: {doc.status}")
            else:
                skipped.append(f"{f.name}: {doc.status} {'; '.join(doc.review_reasons[:2])}")
    for s in skipped:
        print(f"skipped {s}", file=sys.stderr)
    if not bills:
        print("No bills to scan.", file=sys.stderr)
        return 2

    result = scan(bills, site)
    paths = write_all(result, a.out)
    print(f"Saving about Rs {result.headline_inr:,.0f} a year"
          + (f" ({result.headline_with_taxes_inr:,.0f} with taxes)" if result.headline_with_taxes_inr else ""))
    for f in result.findings:
        if f.kind != "info":
            print(f"  [{f.kind}] {f.title}: Rs {f.annual_low_inr:,.0f}-{f.annual_high_inr:,.0f}"
                  + ("  (check)" if f.needs_review else ""))
    print("Report: " + ", ".join(str(p) for p in paths.values()))
    return 1 if result.needs_review else 0


if __name__ == "__main__":
    sys.exit(main())
