"""Shared helpers: build bills by hand, and replay the sample bills through the real extractor."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from energy_savings.model import Bill, Reading, Site

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def bill(start: str, end: str, consumer: str = "C1", category: str | None = None, status: str = "not_stated",
         option: str = "not_stated", conf: dict | None = None, **values) -> Bill:
    conf = conf or {}
    readings = {k: Reading(value=v, source="typed", confidence=conf.get(k, 1.0), needs_review=conf.get(k, 1.0) < 0.8)
                for k, v in values.items() if v is not None}
    return Bill(bill_id=f"{consumer}:{start}", consumer_number=consumer, period_start=date.fromisoformat(start),
                period_end=date.fromisoformat(end), tariff_category=category, reading_status=status,
                tariff_option=option, readings=readings)


def months(year: int, month: int, n: int):
    """(start, end) ISO strings for n consecutive calendar-month bills."""
    out = []
    y, m = year, month
    for _ in range(n):
        ny, nm = y + (m == 12), m % 12 + 1
        out.append((f"{y}-{m:02d}-01", f"{ny}-{nm:02d}-01"))
        y, m = ny, nm
    return out


@pytest.fixture(scope="session")
def sample_docs():
    """The sample bills extracted by the real pipeline (load, ground, validate) with recorded model outputs."""
    from cbam_extractor import Extractor
    from cbam_extractor.documents import SCHEMA_BY_TYPE
    from cbam_extractor.llm import CallInfo

    class Replay:
        def classify(self, doc):  # pragma: no cover - doc type is given
            raise AssertionError("classification should be skipped")

        def extract(self, doc, doc_type):
            data = json.loads((SAMPLES / "model_outputs" / f"{doc.path.stem}.json").read_text())
            return SCHEMA_BY_TYPE[doc_type].model_validate(data), CallInfo("extract", "replay", "replay", "end_turn")

    ex = Extractor(backend=Replay())
    return [ex.extract(p, doc_type="electricity_bill") for p in sorted((SAMPLES / "docs").glob("*.pdf"))]


@pytest.fixture(scope="session")
def sample_site():
    return Site.model_validate_json((SAMPLES / "site.json").read_text())


@pytest.fixture(scope="session")
def truth():
    return json.loads((SAMPLES / "bill_truth.json").read_text())
