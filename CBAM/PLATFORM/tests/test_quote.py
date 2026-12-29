"""Sample order quote: numbers redone by hand, and the buyer statement fits on one page."""

from __future__ import annotations

import pytest
from pypdf import PdfReader

from cbam_platform.reports.quote import build_sample, figures, sample_quote


@pytest.fixture(scope="module")
def sample(worked_example, tmp_path_factory):
    return build_sample(worked_example, tmp_path_factory.mktemp("quote"))


def test_figures_match_hand_arithmetic(worked_example):
    inputs, q, result = sample_quote(worked_example)
    f = figures(q, result)
    price, cf_2027, markup_2027 = 82.32, 0.95, 0.20
    # EU defaults: India 7214 20 00 = 4.27 with the 2027 mark-up; route C Column B benchmark 1.364.
    defaults = (4.27 * (1 + markup_2027) - cf_2027 * 1.364) * price
    # Own data: ae = coal emissions / output; billets at the supplier's SEE; Column A 0.038 + m x 0.065 (route E).
    coal_t, ncv, ef, out, billets = 1920, 5500 * 0.0041868, 94.6, 24000, 25000
    ae = coal_t * ncv / 1000 * ef / out
    m = billets / out
    see = ae + m * 0.0116636116666667
    actual = (see - cf_2027 * (0.038 + m * 0.065)) * price
    assert f.cbam_per_t["defaults"] == pytest.approx(defaults, rel=1e-9)
    assert f.cbam_per_t["actual"] == pytest.approx(actual, rel=1e-9)
    assert f.cbam_order["actual"] == pytest.approx(actual * q.tonnes)
    assert f.saving_order == pytest.approx((defaults - actual) * q.tonnes)
    assert f.walk_away_inclusive["actual"] == pytest.approx(q.floor_eur_per_t + actual)
    assert f.net_if_absorbed["defaults"] < q.floor_eur_per_t < f.net_if_absorbed["actual"]
    # Own data with default billets is worse than plain defaults (the worksheet warns about it).
    assert f.cbam_per_t["own_default"] > f.cbam_per_t["defaults"]


def test_unverified_supplier_is_flagged(worked_example):
    inputs, q, result = sample_quote(worked_example)
    f = figures(q, result)
    assert any("Example Melters" in x for x in f.unverified)


def test_pdfs(sample):
    worksheet, statement, f = sample
    assert len(PdfReader(statement).pages) == 1
    assert len(PdfReader(worksheet).pages) == 1
    text = PdfReader(statement).pages[0].extract_text()
    assert "ESTIMATE pending verification" in text
    assert "INTERNAL" not in text and "floor" not in text.lower()   # nothing internal leaks to the buyer
    assert f"{f.cbam_order['defaults']:,.0f}" in text
