"""Verifier evidence pack: one zip with the reports, the calculation, the trace and the source documents.

A verifier's job is to follow each reported number back to evidence and check the method. The pack is
laid out for that: every number in ``calculation.json`` names the ids of its inputs, every input names
the document (by SHA-256), page and cell it came from, and ``documents/`` holds those files. The
manifest lists a hash for every file so any later change to the pack is detectable.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional

from .. import __version__
from ..engine import reference as ref
from ..engine.calculate import CalculationResult
from ..engine.checks import Check, summary
from ..engine.model import ReportInputs

README = """CBAM evidence pack
==================

Installation: {inst}
Reporting period: {start} to {end}
Prepared: {when} with cbam-platform {version}
Status: {status}

What is in here
---------------
summary.pdf               one-page-per-good summary of the result
communication.xlsx        the communication for the EU declarant, with the calculation as live formulas
calculation.json          every number: value, unit, basis, formula, ids of its inputs, sources
trace.csv                 the same as a table
inputs.json               the inputs exactly as calculated
checks.csv                the accuracy checks and their results
audit_log.json            every correction a person made to an extracted value (who, when, old, new, why)
documents/                the source documents, named by SHA-256 prefix
reference/                the published values used (default values, benchmarks, rules) and their sources
manifest.json             SHA-256 of every file in this pack

How to follow a number
----------------------
Find it in calculation.json (or trace.csv), read its formula and the ids of its inputs, and follow the ids
down until you reach inputs with a source. A source names the document (title and sha256 = the file in
documents/), page, cell or field, and the exact text read.

This pack is prepared by the operator. It is not a verification statement.
"""


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def calculation_json(result: CalculationResult) -> list[dict]:
    out = []
    for q in sorted(result.all_quantities(), key=lambda q: q.id):
        out.append(dict(id=q.id, key=q.key, label=q.label, value=q.value, unit=q.unit, basis=q.basis,
                        formula=q.formula, inputs={k: v.id for k, v in q.inputs.items()},
                        sources=[{k: v for k, v in asdict(s).items() if v is not None} for s in q.sources],
                        note=q.note))
    return out


def build_evidence_pack(inputs: ReportInputs, result: CalculationResult, checks: list[Check], path: Path,
                        workbook: Path, pdf: Path, documents: Iterable[Path] = (), audit_log: Optional[list] = None,
                        status: str = "draft") -> dict:
    files: dict[str, bytes] = {}
    files["summary.pdf"] = Path(pdf).read_bytes()
    files["communication.xlsx"] = Path(workbook).read_bytes()
    calc = calculation_json(result)
    files["calculation.json"] = json.dumps(calc, indent=1, default=str).encode()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "label", "value", "unit", "basis", "formula", "inputs", "sources"])
    for q in calc:
        w.writerow([q["id"], q["label"], q["value"], q["unit"], q["basis"], q["formula"] or "",
                    " ".join(f"{k}={v}" for k, v in q["inputs"].items()),
                    " | ".join(", ".join(f"{k}={v}" for k, v in s.items()) for s in q["sources"])])
    files["trace.csv"] = buf.getvalue().encode()
    files["inputs.json"] = inputs.model_dump_json(indent=1).encode()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["severity", "code", "category", "title", "detail", "value", "expected"])
    for c in checks:
        w.writerow([c.severity, c.code, c.category, c.title, c.detail, c.value, c.expected])
    files["checks.csv"] = buf.getvalue().encode()
    files["audit_log.json"] = json.dumps(audit_log or [], indent=1, default=str).encode()

    doc_index = []
    for d in documents:
        d = Path(d)
        b = d.read_bytes()
        h = _sha(b)
        name = f"documents/{h[:12]}_{d.name}"
        files[name] = b
        doc_index.append({"file": name, "original_name": d.name, "sha256": h})
    files["documents/index.json"] = json.dumps(doc_index, indent=1).encode()

    # published values actually used
    used_dv, used_bm = set(), set()
    for p_in in inputs.processes:
        for g in p_in.goods:
            used_dv.add((inputs.installation.country, g.cn_code))
            used_bm.add(ref.clean_cn(g.cn_code)[:8])
        for pr in p_in.precursors:
            used_dv.add((pr.country_of_origin, pr.cn_code))
            used_bm.add(ref.clean_cn(pr.cn_code)[:8])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["country", "cn_code", "description", "direct", "indirect", "total", "route"])
    for country, cn in sorted(used_dv):
        r = ref.find_default(country, cn)
        w.writerow([r.country, r.cn_code, r.description, r.direct, r.indirect, r.total, r.route])
    files["reference/default_values_used.csv"] = buf.getvalue().encode()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["cn_code", "description", "col_a", "col_a_route", "col_b", "col_b_route"])
    for cn in sorted(used_bm):
        for r in ref.benchmark_rows(cn):
            w.writerow([r.cn_code, r.description, r.col_a, r.col_a_route, r.col_b, r.col_b_route])
    files["reference/benchmarks_used.csv"] = buf.getvalue().encode()
    files["reference/rules.json"] = json.dumps(ref.rules(), indent=1).encode()
    files["reference/sources.json"] = json.dumps(ref.sources(), indent=1).encode()

    inst = inputs.installation
    files["README.txt"] = README.format(inst=f"{inst.name}, {inst.city}, {inst.country}", start=inputs.settings.period_start,
                                        end=inputs.settings.period_end, when=dt.datetime.now().isoformat(timespec="seconds"),
                                        version=__version__, status=status.upper()).encode()
    manifest = {
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "tool": f"cbam-platform {__version__}",
        "status": status,
        "checks": summary(checks),
        "files": {name: {"sha256": _sha(b), "bytes": len(b)} for name, b in sorted(files.items())},
    }
    files["manifest.json"] = json.dumps(manifest, indent=1).encode()

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, b in sorted(files.items()):
            z.writestr(name, b)
    return manifest
