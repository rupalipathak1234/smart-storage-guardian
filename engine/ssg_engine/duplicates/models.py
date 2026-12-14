"""Typed data models and exceptions for Phase 5 Duplicate File Detection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

DuplicateStage = Literal[
    "querying_candidates",
    "validating_snapshot",
    "partial_hashing",
    "full_hashing",
    "grouping",
]


class DuplicateDetectionError(Exception):
    """Base exception for Phase 5 duplicate file detection errors."""


class IncompleteSessionError(DuplicateDetectionError):
    """Raised when duplicate detection is invoked on a non-completed scan session."""


@dataclass(frozen=True, slots=True)
class DuplicateFileError:
    """Isolated per-file error encountered while validating or hashing a candidate."""

    file_id: int
    path: Path
    stage: str
    error_type: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "file_id": self.file_id,
            "path": str(self.path),
            "stage": self.stage,
            "error_type": self.error_type,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class DuplicateProgress:
    """Progress snapshot emitted during duplicate detection."""

    stage: DuplicateStage
    processed_files: int
    total_candidate_files: int
    bytes_hashed: int
    current_path: Path | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "stage": self.stage,
            "processed_files": self.processed_files,
            "total_candidate_files": self.total_candidate_files,
            "bytes_hashed": self.bytes_hashed,
            "current_path": str(self.current_path) if self.current_path is not None else None,
        }


@dataclass(frozen=True, slots=True)
class DuplicateFileEntry:
    """Single file observation belonging to a confirmed SHA-256 group."""

    file_id: int
    name: str
    path: Path
    modified_at: datetime | None
    device_id: int | None
    inode: int | None
    nlink: int
    physical_identity_known: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "file_id": self.file_id,
            "name": self.name,
            "path": str(self.path),
            "modified_at": self.modified_at.isoformat() if self.modified_at is not None else None,
            "device_id": self.device_id,
            "inode": self.inode,
            "nlink": self.nlink,
            "physical_identity_known": self.physical_identity_known,
        }


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    """Confirmed exact-content duplicate group sharing size and full SHA-256."""

    sha256: str
    file_size_bytes: int
    entries: tuple[DuplicateFileEntry, ...]
    total_path_count: int
    distinct_physical_copies: int
    has_hard_links: bool
    has_unknown_physical_identity: bool
    estimated_duplicate_bytes: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "sha256": self.sha256,
            "file_size_bytes": self.file_size_bytes,
            "total_path_count": self.total_path_count,
            "distinct_physical_copies": self.distinct_physical_copies,
            "has_hard_links": self.has_hard_links,
            "has_unknown_physical_identity": self.has_unknown_physical_identity,
            "estimated_duplicate_bytes": self.estimated_duplicate_bytes,
            "entries": [entry.to_dict() for entry in self.entries],
        }


@dataclass(frozen=True, slots=True)
class DuplicateDetectionReport:
    """Structured read-only report produced by ``DuplicateDetector.detect``."""

    scan_session_id: int
    root_path: Path
    cancelled: bool
    min_file_size_bytes: int
    total_files_in_session: int
    skipped_empty_files: int
    size_candidate_files: int
    partial_hashed_files: int
    full_hashed_files: int
    duplicate_groups: tuple[DuplicateGroup, ...]
    hard_link_only_groups: tuple[DuplicateGroup, ...]
    total_duplicate_files: int
    total_distinct_duplicate_copies: int
    unknown_physical_identity_files: int
    estimated_duplicate_bytes: int
    errors: tuple[DuplicateFileError, ...]
    duration_seconds: float
    disclaimer: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "scan_session_id": self.scan_session_id,
            "root_path": str(self.root_path),
            "cancelled": self.cancelled,
            "min_file_size_bytes": self.min_file_size_bytes,
            "total_files_in_session": self.total_files_in_session,
            "skipped_empty_files": self.skipped_empty_files,
            "size_candidate_files": self.size_candidate_files,
            "partial_hashed_files": self.partial_hashed_files,
            "full_hashed_files": self.full_hashed_files,
            "duplicate_group_count": len(self.duplicate_groups),
            "hard_link_only_group_count": len(self.hard_link_only_groups),
            "total_duplicate_files": self.total_duplicate_files,
            "total_distinct_duplicate_copies": self.total_distinct_duplicate_copies,
            "unknown_physical_identity_files": self.unknown_physical_identity_files,
            "estimated_duplicate_bytes": self.estimated_duplicate_bytes,
            "error_count": len(self.errors),
            "duration_seconds": round(self.duration_seconds, 6),
            "disclaimer": self.disclaimer,
            "duplicate_groups": [group.to_dict() for group in self.duplicate_groups],
            "hard_link_only_groups": [group.to_dict() for group in self.hard_link_only_groups],
            "errors": [err.to_dict() for err in self.errors],
        }
