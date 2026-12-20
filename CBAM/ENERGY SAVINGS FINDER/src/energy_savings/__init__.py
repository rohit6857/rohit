"""Energy savings finder: reads electricity bills and works out what the factory is overpaying."""

__version__ = "0.1.0"

from .ingest import from_csv, from_evidence, from_evidence_many  # noqa: E402
from .model import Bill, DGMonth, ProductionMonth, Reading, Site  # noqa: E402
from .scan import ScanResult, scan  # noqa: E402

__all__ = ["Bill", "DGMonth", "ProductionMonth", "Reading", "ScanResult", "Site", "from_csv", "from_evidence",
           "from_evidence_many", "scan"]
