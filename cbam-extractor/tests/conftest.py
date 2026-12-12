"""Shared fixtures: a backend that replays recorded model outputs instead of calling the API."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Callable, Optional

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cbam_extractor.documents import SCHEMA_BY_TYPE, Classification, DocType  # noqa: E402
from cbam_extractor.llm import CallInfo  # noqa: E402
from cbam_extractor.loaders import LoadedDocument  # noqa: E402

DOCS = ROOT / "samples" / "docs"
OUTPUTS = ROOT / "samples" / "model_outputs"

SAMPLE_TYPES = {
    "electricity_bill_2026-10.pdf": DocType.electricity_bill,
    "electricity_bill_2026-10_scan.jpg": DocType.electricity_bill,
    "coal_invoice_SCT-2026-1142.pdf": DocType.fuel_invoice,
    "furnace_oil_lpg_invoice_PE-88315.pdf": DocType.fuel_invoice,
    "billet_invoice_MGI-T-5521.pdf": DocType.precursor_invoice,
    "scrap_invoice_SM-0931.pdf": DocType.precursor_invoice,
    "production_register_2026-10.xlsx": DocType.production_log,
    "tally_sales_register_2026-10.csv": DocType.sales_register,
}


def recorded_output(stem: str) -> dict:
    return json.loads((OUTPUTS / f"{stem}.json").read_text())


class ReplayBackend:
    """Returns the recorded ideal output for each sample, optionally mutated by a test."""

    def __init__(self, mutate: Optional[Callable[[str, dict], dict]] = None,
                 classification: Optional[Classification] = None):
        self.mutate = mutate
        self.classification = classification
        self.calls: list[str] = []

    def classify(self, doc: LoadedDocument):
        self.calls.append("classify")
        c = self.classification or Classification(
            doc_type=SAMPLE_TYPES.get(doc.path.name, DocType.unknown), confidence=0.97, language="en",
            reason="replayed")
        return c, CallInfo("classify", "replay", "replay", "end_turn")

    def extract(self, doc: LoadedDocument, doc_type: DocType):
        self.calls.append(f"extract:{doc_type.value}")
        data = copy.deepcopy(recorded_output(doc.path.stem))
        if self.mutate:
            data = self.mutate(doc.path.stem, data)
        model = SCHEMA_BY_TYPE[doc_type].model_validate(data)
        return model, CallInfo(f"extract:{doc_type.value}", "replay", "replay", "end_turn", 1000, 500)


@pytest.fixture
def replay():
    return ReplayBackend()
