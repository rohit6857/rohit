"""Live extraction against the Claude API. Skipped unless credentials are set.

Run with:  ANTHROPIC_API_KEY=... pytest -m live -s
"""

import os

import pytest

from cbam_extractor import Extractor
from cbam_extractor.llm import ClaudeBackend

from conftest import DOCS

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CBAM_LIVE_TESTS")),
                       reason="needs ANTHROPIC_API_KEY (or CBAM_LIVE_TESTS=1 with `ant auth login`)"),
]


@pytest.fixture(scope="module")
def extractor():
    return Extractor(ClaudeBackend())


def _records(r, kind):
    return [x for x in r.records if x.record_type == kind]


def test_live_electricity_bill(extractor):
    r = extractor.extract(DOCS / "electricity_bill_2026-10.pdf")
    assert r.classification.doc_type.value == "electricity_bill"
    grid = next(x for x in _records(r, "electricity") if x.source == "grid")
    assert grid.quantity_mwh == pytest.approx(1245.6)
    assert grid.period == "2026-10"
    assert not [i for i in r.issues if i.severity == "error"], r.issues


def test_live_scan(extractor):
    r = extractor.extract(DOCS / "electricity_bill_2026-10_scan.jpg", doc_type="electricity_bill")
    grid = next(x for x in _records(r, "electricity") if x.source == "grid")
    assert grid.quantity_mwh == pytest.approx(1245.6)


def test_live_billet_invoice(extractor):
    r = extractor.extract(DOCS / "billet_invoice_MGI-T-5521.pdf")
    (b,) = _records(r, "precursor")
    assert b.quantity_t == pytest.approx(250.36)
    assert set(b.heat_numbers) == {"H24-1187", "H24-1188", "H24-1191"}


def test_live_production_register(extractor):
    r = extractor.extract(DOCS / "production_register_2026-10.xlsx")
    assert len(_records(r, "output")) == 10
