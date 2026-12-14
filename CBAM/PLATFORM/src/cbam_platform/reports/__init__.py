"""Report outputs: communication workbook (Excel), summary PDF and verifier evidence pack."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from ..engine.calculate import CalculationResult, calculate
from ..engine.checks import Check, blocking, run_checks
from ..engine.model import ReportInputs
from .evidence import build_evidence_pack
from .pdf import build_pdf
from .workbook import build_workbook


@dataclass
class ReportSet:
    result: CalculationResult
    checks: list[Check]
    workbook: Path
    pdf: Path
    evidence_pack: Path
    manifest: dict

    @property
    def blocked(self) -> bool:
        return bool(blocking(self.checks))


def generate_reports(inputs: ReportInputs, out_dir: Path, documents: Iterable[Path] = (),
                     audit_log: Optional[list] = None, unreviewed_documents: Optional[list[str]] = None,
                     stem: str = "cbam") -> ReportSet:
    """Calculate, check and write all three outputs. Reports with blocking errors are marked DRAFT."""
    out_dir = Path(out_dir)
    result = calculate(inputs)
    checks = run_checks(inputs, result, unreviewed_documents)
    status = "draft - fix errors" if blocking(checks) else "ready for verification"
    wb = out_dir / f"{stem}_communication.xlsx"
    pdf = out_dir / f"{stem}_summary.pdf"
    zp = out_dir / f"{stem}_evidence_pack.zip"
    build_workbook(inputs, result, checks, wb, status)
    build_pdf(inputs, result, checks, pdf, status)
    manifest = build_evidence_pack(inputs, result, checks, zp, wb, pdf, documents, audit_log, status)
    return ReportSet(result, checks, wb, pdf, zp, manifest)


__all__ = ["ReportSet", "generate_reports", "build_workbook", "build_pdf", "build_evidence_pack"]
