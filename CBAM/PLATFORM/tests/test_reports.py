"""Accuracy test 3: the Excel workbook, recalculated by LibreOffice, agrees with the engine.

The workbook's 2_Calculation sheet rebuilds the whole method as live Excel formulas: a second
implementation written separately from the Python. If both agree on every result, a formula error in
either one would have to be made identically in both.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
import hashlib

import openpyxl
import pytest

from cbam_platform.demo import reroller_inputs
from cbam_platform.engine import calculate
from cbam_platform.engine.checks import run_checks
from cbam_platform.reports import generate_reports
from cbam_platform.reports.workbook import build_workbook


@pytest.fixture(scope="module")
def reports(worked_example, tmp_path_factory):
    out = tmp_path_factory.mktemp("rep")
    return generate_reports(reroller_inputs(worked_example), out, documents=[worked_example], stem="t")


@pytest.mark.libreoffice
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
@pytest.mark.parametrize("workbook_benchmarks,no_supplier", [(False, False), (True, False), (False, True)])
def test_excel_formulas_agree_with_engine(worked_example, tmp_path, workbook_benchmarks, no_supplier):
    inputs = reroller_inputs(worked_example, workbook_benchmarks=workbook_benchmarks)
    if no_supplier:
        inputs.processes[0].precursors[0].supplier = None
    res = calculate(inputs)
    cells = build_workbook(inputs, res, run_checks(inputs, res), tmp_path / "w.xlsx")
    subprocess.run(["soffice", "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(tmp_path / "r"),
                    str(tmp_path / "w.xlsx")], check=True, capture_output=True, timeout=180)
    ws = openpyxl.load_workbook(tmp_path / "r" / "w.xlsx", data_only=True)["2_Calculation"]
    p = res.processes[0]
    sc = p.scenarios["72142000"]
    expect = {"P1.ae": p.own_specific.value, "P1.al": p.activity_level.value, "P1.attr": p.attributed_emissions.value,
              "P1.see.actual": p.see["actual"].value, "P1.see.own_default": p.see["own_default"].value}
    for s in sc:
        expect[f"72142000.see.{s}"] = sc[s].see.value
        expect[f"72142000.sefa.{s}"] = sc[s].sefa.value
        expect[f"72142000.cert.{s}"] = sc[s].certificates_per_t.value
        expect[f"72142000.eur.{s}"] = sc[s].cost_eur_per_t.value
        expect[f"72142000.inr.{s}"] = sc[s].cost_inr_per_t.value
    for key, want in expect.items():
        got = ws[cells[key].replace("$", "")].value
        assert got == pytest.approx(want, rel=1e-9, abs=1e-12), key


def test_outputs_exist_and_ready(reports):
    assert not reports.blocked
    assert reports.workbook.stat().st_size > 10_000
    assert reports.pdf.read_bytes()[:4] == b"%PDF"
    wb = openpyxl.load_workbook(reports.workbook)
    assert wb.sheetnames == ["0_ReadMe", "1_Communication", "2_Calculation", "3_Activity_data", "4_Savings",
                             "5_Checks", "6_Trace", "7_Template_map"]


def test_activity_sheet_keeps_source_cells(reports):
    ws = openpyxl.load_workbook(reports.workbook)["3_Activity_data"]
    cells = [ws.cell(r, 9).value for r in range(4, ws.max_row + 1)]
    assert "3_Bills!C5" in cells and "3_Bills!J16" in cells


def test_evidence_pack_manifest_hashes(reports):
    with zipfile.ZipFile(reports.evidence_pack) as z:
        man = json.loads(z.read("manifest.json"))
        for name, meta in man["files"].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == meta["sha256"], name
        calc = json.loads(z.read("calculation.json"))
        ids = {q["id"] for q in calc}
        for q in calc:
            assert set(q["inputs"].values()) <= ids
        assert any(n.startswith("documents/") and n.endswith(".xlsx") for n in z.namelist())
        dv = z.read("reference/default_values_used.csv").decode()
        assert "72142000" in dv and "72071116" in dv


def test_blocking_errors_mark_reports_draft(worked_example, tmp_path):
    inputs = reroller_inputs(worked_example)
    inputs.processes[0].precursors[0].supplier.verified = False
    rs = generate_reports(inputs, tmp_path)
    assert rs.blocked and rs.manifest["status"].startswith("draft")
