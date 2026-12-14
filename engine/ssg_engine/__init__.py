"""Smart Storage Guardian Python engine package."""

from ssg_engine.core.models import (
    CancellationToken,
    FileEntry,
    ScanError,
    ScanResult,
)
from ssg_engine.scanner.file_scanner import FileScanner, scan_directory

__version__ = "0.1.0"

__all__ = [
    "CancellationToken",
    "FileEntry",
    "FileScanner",
    "ScanError",
    "ScanResult",
    "__version__",
    "scan_directory",
]
