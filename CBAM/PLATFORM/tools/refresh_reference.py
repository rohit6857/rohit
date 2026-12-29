"""Rebuild the reference tables from the Commission's published workbooks.

Usage:
    python tools/refresh_reference.py DEFAULT_VALUES.xlsx BENCHMARKS.xlsx

Download both from the CBAM legislation and guidance page
(https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/cbam-legislation-and-guidance_en):
the default values workbook (Annex I of Impl. Reg. 2025/2621 as corrected by 2026/1740) and the
benchmarks workbook (Impl. Reg. 2025/2620). Both say they are for information only and the
Regulations are the legal text, so a change here should be checked against EUR-Lex.

Writes src/cbam_platform/reference/default_values.csv, benchmarks.csv and sources.json.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import openpyxl

OUT = Path(__file__).resolve().parents[1] / "src" / "cbam_platform" / "reference"
SECTORS_KEPT = ("Cement", "Fertilisers", "Aluminium", "Hydrogen", "Iron and steel")
HIGHEST = "Highest (Annex IV)"  # used where no value is published for the country


def _num(v):
    if v in (None, "", "-", "N/A", "n/a", "see below"):
        return ""
    if isinstance(v, (int, float)):
        return repr(float(v))
    return repr(float(str(v).replace(",", ".")))


def defaults(path: Path) -> int:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = []
    for ws in wb.worksheets:
        if ws.title in ("Overview", "Version History"):
            continue
        country = None
        sector = None
        for i, r in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                country = HIGHEST if ws.title == "Annex IV" else r[0]
                continue
            if r[0] is None or str(r[0]).startswith("Product CN"):
                continue
            code = str(r[0]).strip()
            if all(v in (None, "") for v in r[1:]):
                sector = code
                continue
            if sector not in SECTORS_KEPT:
                continue
            if str(r[2]).strip().lower() == "see below":
                continue
            if ws.title == "Annex IV":   # one value column: the highest default value (total)
                rows.append(dict(country=country, sector=sector, cn_code=code.replace(" ", ""), description=r[1],
                                 direct="", indirect="", total=_num(r[2]), route=(r[3] or "").strip()))
                continue
            rows.append(dict(country=country, sector=sector, cn_code=code.replace(" ", ""), description=r[1],
                             direct=_num(r[2]), indirect=_num(r[3]), total=_num(r[4]),
                             route=(r[5] or "").strip()))
    with open(OUT / "default_values.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def benchmarks(path: Path) -> int:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["Benchmarks"]
    rows = []
    cur = None
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[0] is not None and not isinstance(r[0], (int, float)) and r[2] is None and r[4] is None:
            continue  # sector heading
        if r[0] is not None:
            cur = (str(int(r[0])) if isinstance(r[0], (int, float)) else str(r[0])).replace(" ", ""), r[1]
        if cur is None:
            continue
        rows.append(dict(cn_code=cur[0], description=cur[1],
                         col_a=_num(r[2]), col_a_route=(r[3] or "").strip(),
                         col_b=_num(r[4]), col_b_route=(r[5] or "").strip()))
    with open(OUT / "benchmarks.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def main(argv: list[str]) -> None:
    dv, bm = Path(argv[1]), Path(argv[2])
    n_dv, n_bm = defaults(dv), benchmarks(bm)
    sources = {
        "retrieved": dt.date.today().isoformat(),
        "default_values": {
            "file": dv.name, "sha256": hashlib.sha256(dv.read_bytes()).hexdigest(), "rows": n_dv,
            "legal_basis": "Impl. Reg. (EU) 2025/2621 Annex I as corrected by Impl. Reg. (EU) 2026/1740 (applies from 1 Jan 2026)",
            "workbook_version": "v2, 6 Aug 2026 (information only)",
        },
        "benchmarks": {
            "file": bm.name, "sha256": hashlib.sha256(bm.read_bytes()).hexdigest(), "rows": n_bm,
            "legal_basis": "Impl. Reg. (EU) 2025/2620 Annex (benchmarks for the free allocation adjustment)",
            "workbook_version": "v1 (information only)",
        },
        "page": "https://taxation-customs.ec.europa.eu/carbon-border-adjustment-mechanism/cbam-legislation-and-guidance_en",
    }
    (OUT / "sources.json").write_text(json.dumps(sources, indent=2) + "\n")
    print(f"default values: {n_dv} rows, benchmarks: {n_bm} rows -> {OUT}")


if __name__ == "__main__":
    main(sys.argv)
