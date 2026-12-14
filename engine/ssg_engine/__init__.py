"""Smart Storage Guardian Python engine package."""

from ssg_engine.core.models import (
    CancellationToken,
    FileEntry,
    ScanError,
    ScanResult,
)
from ssg_engine.scanner.file_scanner import FileScanner, scan_directory
from ssg_engine.services.scan_service import ScanReport, ScanService

__version__ = "0.1.0"

__all__ = [
    "CancellationToken",
    "FileEntry",
    "FileScanner",
    "ScanError",
    "ScanReport",
    "ScanResult",
    "ScanService",
    "__version__",
    "scan_directory",
]
