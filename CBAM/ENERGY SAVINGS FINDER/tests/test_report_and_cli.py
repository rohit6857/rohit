import json
from pathlib import Path

import pdfplumber

from energy_savings import from_csv, scan
from energy_savings.cli import main
from energy_savings.report import to_markdown, write_all

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "examples" / "worked_example_bills.csv"


def test_markdown_and_pdf(tmp_path):
    r = scan(from_csv(CSV))
    md = to_markdown(r)
    assert "You can save about ₹11.23 lakh a year" in md
    assert "| Improve power factor | ₹8.21 lakh | Exact from your bills |" in md
    paths = write_all(r, tmp_path)
    with pdfplumber.open(paths["pdf"]) as pdf:
        text = "\n".join(p.extract_text() for p in pdf.pages)
    assert "Rs 11.23 lakh" in text and "How each number was worked out" in text
    data = json.loads(paths["json"].read_text())
    assert data["headline_inr"] == r.headline_inr


def test_cli_exit_codes(tmp_path, sample_docs, sample_site):
    assert main([str(CSV), "--out", str(tmp_path / "a")]) == 0
    # Extractor results saved as JSON scan with no API call; the sample year has a recalculation mismatch to check
    for d in sample_docs:
        (tmp_path / f"{d.file_name}.json").write_text(d.model_dump_json())
    site = tmp_path / "site.json"
    site.write_text(sample_site.model_dump_json())
    files = sorted(str(p) for p in tmp_path.glob("sample_bill_*.json"))
    assert main(files + ["--site", str(site), "--out", str(tmp_path / "b")]) == 1
    assert (tmp_path / "b" / "energy_scan.pdf").exists()
    assert main([str(tmp_path / "site.json"), "--out", str(tmp_path / "c")]) == 2
