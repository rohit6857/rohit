"""CBAM document extractor: Indian exporter documents to auditable activity data."""

__version__ = "0.2.0"

from .documents import DocType  # noqa: E402
from .pipeline import DuplicateIndex, EvidenceDocument, Extractor  # noqa: E402
from .batch import BatchReport, Installation, extract_batch  # noqa: E402

__all__ = ["BatchReport", "DocType", "DuplicateIndex", "EvidenceDocument", "Extractor", "Installation",
           "extract_batch", "__version__"]
