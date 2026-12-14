from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

WORKBOOK = ROOT / "examples" / "CBAM_worked_example_TMT_7214.xlsx"


@pytest.fixture(scope="session")
def worked_example() -> Path:
    return WORKBOOK
