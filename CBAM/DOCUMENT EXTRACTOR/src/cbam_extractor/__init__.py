"""CBAM document extractor: Indian exporter documents to auditable activity data."""

__version__ = "0.1.0"

from .documents import DocType  # noqa: E402
from .pipeline import DuplicateIndex, EvidenceDocument, Extractor  # noqa: E402

__all__ = ["DocType", "DuplicateIndex", "EvidenceDocument", "Extractor", "__version__"]
