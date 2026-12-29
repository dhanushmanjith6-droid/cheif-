"""CHIEF 5.0 Phase 6 — Native Microsoft Office COM Automation Package (`pywin32` STA Worker)."""

from .com_worker import OfficeCOMWorker, get_office_com_worker
from .excel import ExcelCOMAdapter, build_formula_from_request
from .export_manager import OfficeExportManager
from .office_manager import OfficeManager
from .office_verifier import IndependentQualityInspector
from .powerpoint import PowerPointCOMAdapter
from .word import WordCOMAdapter

__all__ = [
    "OfficeCOMWorker",
    "get_office_com_worker",
    "OfficeManager",
    "PowerPointCOMAdapter",
    "ExcelCOMAdapter",
    "WordCOMAdapter",
    "build_formula_from_request",
    "IndependentQualityInspector",
    "OfficeExportManager",
]
