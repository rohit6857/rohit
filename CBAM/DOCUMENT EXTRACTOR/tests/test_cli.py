import json

from cbam_extractor import cli, llm

from conftest import DOCS, ReplayBackend


def test_cli_writes_results(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(llm, "ClaudeBackend", lambda **kw: ReplayBackend())
    code = cli.main([str(DOCS / "billet_invoice_MGI-T-5521.pdf"), str(DOCS / "electricity_bill_2026-10_scan.jpg"),
                     "--out", str(tmp_path)])
    assert code == 1  # the scan needs review
    data = json.loads((tmp_path / "billet_invoice_MGI-T-5521.json").read_text())
    assert data["status"] == "auto_accepted"
    assert data["records"][0]["quantity_t"] == 250.36
    err = capsys.readouterr().err
    assert "electricity_bill_2026-10_scan.jpg: needs_review" in err
