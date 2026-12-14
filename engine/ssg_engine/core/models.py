"""Data models and future-compatible cancellation primitives for storage scanning."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any


@dataclass(frozen=True, slots=True)
class FileEntry:
    """Metadata collected for a single scanned file without reading file contents.

    Attributes:
        name: Base file name including extension.
        path: Absolute filesystem path to the file.
        extension: Lowercased file suffix (e.g. ``".txt"``), or ``""`` if none.
        size_bytes: File size in bytes.
        created_at: UTC creation timestamp when supported by the OS/filesystem, else ``None``.
        modified_at: UTC last modification timestamp when available and valid, else ``None``.
        accessed_at: UTC last access timestamp when available, else ``None``.
    """

    name: str
    path: Path
    extension: str
    size_bytes: int
    created_at: datetime | None
    modified_at: datetime | None
    accessed_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the file entry into JSON-compatible primitives."""
        return {
            "name": self.name,
            "path": str(self.path),
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "created_at": self.created_at.isoformat() if self.created_at is not None else None,
            "modified_at": self.modified_at.isoformat() if self.modified_at is not None else None,
            "accessed_at": self.accessed_at.isoformat() if self.accessed_at is not None else None,
        }


@dataclass(frozen=True, slots=True)
class ScanError:
    """Non-fatal error encountered while scanning a specific filesystem path."""

    path: Path
    error_type: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize the scan error into JSON-compatible primitives."""
        return {
            "path": str(self.path),
            "error_type": self.error_type,
            "message": self.message,
        }


@dataclass(slots=True)
class ScanResult:
    """Aggregated read-only scan output and summary statistics."""

    root_path: Path
    files: list[FileEntry] = field(default_factory=list)
    total_files: int = 0
    total_folders: int = 0
    total_size_bytes: int = 0
    skipped_symlinks: int = 0
    errors: list[ScanError] = field(default_factory=list)
    cancelled: bool = False
    duration_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize the scan result into JSON-compatible primitives."""
        return {
            "root_path": str(self.root_path),
            "total_files": self.total_files,
            "total_folders": self.total_folders,
            "total_size_bytes": self.total_size_bytes,
            "skipped_symlinks": self.skipped_symlinks,
            "cancelled": self.cancelled,
            "duration_seconds": round(self.duration_seconds, 6),
            "errors": [err.to_dict() for err in self.errors],
            "files": [entry.to_dict() for entry in self.files],
        }


class CancellationToken:
    """Thread-safe cooperative cancellation token for long-running scans."""

    def __init__(self) -> None:
        self._event = Event()

    @property
    def is_cancelled(self) -> bool:
        """Return ``True`` if cancellation has been requested."""
        return self._event.is_set()

    def cancel(self) -> None:
        """Signal any active operation observing this token to stop."""
        self._event.set()

    def reset(self) -> None:
        """Clear the cancellation signal so the token can be reused."""
        self._event.clear()
