"""Typed result models and exceptions for Phase 4 Storage Analytics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


class AnalyticsError(Exception):
    """Base exception for storage analytics errors."""


class SessionNotFoundError(AnalyticsError, LookupError):
    """Raised when a requested ``scan_session_id`` does not exist."""


class AmbiguousPathError(AnalyticsError):
    """Raised when duplicate ``observed_path`` rows make path-based diffing ambiguous."""


@dataclass(frozen=True, slots=True)
class ExtensionStat:
    """Storage statistics aggregated for a single normalized file extension."""

    extension: str
    file_count: int
    total_size_bytes: int
    share_of_bytes: float

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "extension": self.extension,
            "file_count": self.file_count,
            "total_size_bytes": self.total_size_bytes,
            "share_of_bytes": round(self.share_of_bytes, 6),
        }


@dataclass(frozen=True, slots=True)
class LargestFileEntry:
    """Metadata summary for one of the largest observed files in a scan session."""

    file_id: int
    name: str
    path: Path
    extension: str
    size_bytes: int
    modified_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "file_id": self.file_id,
            "name": self.name,
            "path": str(self.path),
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at.isoformat() if self.modified_at is not None else None,
        }


@dataclass(frozen=True, slots=True)
class FolderStat:
    """Storage usage for a folder with disjoint direct metrics and subtree rollups.

    Note:
        ``direct_file_count`` and ``direct_size_bytes`` count only files whose
        immediate parent is ``folder_path``, so summing direct metrics across all
        folders equals the session totals with zero double counting.
        ``recursive_file_count`` and ``recursive_size_bytes`` include descendants
        and must never be summed across ancestor and descendant folders.
    """

    folder_path: Path
    parent_path: Path | None
    depth: int
    direct_file_count: int
    direct_size_bytes: int
    recursive_file_count: int
    recursive_size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "folder_path": str(self.folder_path),
            "parent_path": str(self.parent_path) if self.parent_path is not None else None,
            "depth": self.depth,
            "direct_file_count": self.direct_file_count,
            "direct_size_bytes": self.direct_size_bytes,
            "recursive_file_count": self.recursive_file_count,
            "recursive_size_bytes": self.recursive_size_bytes,
        }


@dataclass(frozen=True, slots=True)
class FolderStorageReport:
    """Aggregated folder-level storage breakdown for a scan session."""

    scan_session_id: int
    root_path: Path
    total_files: int
    total_size_bytes: int
    folders: tuple[FolderStat, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "scan_session_id": self.scan_session_id,
            "root_path": str(self.root_path),
            "total_files": self.total_files,
            "total_size_bytes": self.total_size_bytes,
            "folders": [folder.to_dict() for folder in self.folders],
        }


@dataclass(frozen=True, slots=True)
class AgeBucket:
    """Non-overlapping age bucket computed from ``observed_modified_at``."""

    label: str
    min_age_days: int
    max_age_days: int | None
    file_count: int
    total_size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "label": self.label,
            "min_age_days": self.min_age_days,
            "max_age_days": self.max_age_days,
            "file_count": self.file_count,
            "total_size_bytes": self.total_size_bytes,
        }


@dataclass(frozen=True, slots=True)
class AgeAnalysisReport:
    """Age-based storage distribution derived strictly from ``observed_modified_at``."""

    scan_session_id: int
    reference_time: datetime
    buckets: tuple[AgeBucket, ...]
    missing_timestamp_count: int
    missing_timestamp_size_bytes: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "scan_session_id": self.scan_session_id,
            "reference_time": self.reference_time.isoformat(),
            "buckets": [bucket.to_dict() for bucket in self.buckets],
            "missing_timestamp_count": self.missing_timestamp_count,
            "missing_timestamp_size_bytes": self.missing_timestamp_size_bytes,
        }


@dataclass(frozen=True, slots=True)
class CategoryStat:
    """Storage totals grouped into a high-level storage category."""

    category: str
    file_count: int
    total_size_bytes: int
    share_of_bytes: float

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "category": self.category,
            "file_count": self.file_count,
            "total_size_bytes": self.total_size_bytes,
            "share_of_bytes": round(self.share_of_bytes, 6),
        }


@dataclass(frozen=True, slots=True)
class FileObservationSummary:
    """Compact summary of an added or removed observation in a session diff."""

    file_id: int
    name: str
    path: Path
    extension: str
    size_bytes: int
    modified_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "file_id": self.file_id,
            "name": self.name,
            "path": str(self.path),
            "extension": self.extension,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at.isoformat() if self.modified_at is not None else None,
        }


@dataclass(frozen=True, slots=True)
class ChangedObservation:
    """Observation present at the same ``observed_path`` whose size or mtime changed."""

    path: Path
    baseline_file_id: int
    target_file_id: int
    baseline_size_bytes: int
    target_size_bytes: int
    size_delta_bytes: int
    baseline_modified_at: datetime | None
    target_modified_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "path": str(self.path),
            "baseline_file_id": self.baseline_file_id,
            "target_file_id": self.target_file_id,
            "baseline_size_bytes": self.baseline_size_bytes,
            "target_size_bytes": self.target_size_bytes,
            "size_delta_bytes": self.size_delta_bytes,
            "baseline_modified_at": (
                self.baseline_modified_at.isoformat()
                if self.baseline_modified_at is not None
                else None
            ),
            "target_modified_at": (
                self.target_modified_at.isoformat() if self.target_modified_at is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class SessionComparisonReport:
    """Provisional path-based comparison between two persisted scan sessions."""

    baseline_session_id: int
    target_session_id: int
    baseline_root_path: Path
    target_root_path: Path
    same_root: bool
    added_count: int
    removed_count: int
    changed_count: int
    unchanged_count: int
    total_added_bytes: int
    total_removed_bytes: int
    unchanged_size_bytes: int
    net_size_delta_bytes: int
    added: tuple[FileObservationSummary, ...]
    removed: tuple[FileObservationSummary, ...]
    changed: tuple[ChangedObservation, ...]
    limitations_note: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "baseline_session_id": self.baseline_session_id,
            "target_session_id": self.target_session_id,
            "baseline_root_path": str(self.baseline_root_path),
            "target_root_path": str(self.target_root_path),
            "same_root": self.same_root,
            "added_count": self.added_count,
            "removed_count": self.removed_count,
            "changed_count": self.changed_count,
            "unchanged_count": self.unchanged_count,
            "total_added_bytes": self.total_added_bytes,
            "total_removed_bytes": self.total_removed_bytes,
            "unchanged_size_bytes": self.unchanged_size_bytes,
            "net_size_delta_bytes": self.net_size_delta_bytes,
            "added": [item.to_dict() for item in self.added],
            "removed": [item.to_dict() for item in self.removed],
            "changed": [item.to_dict() for item in self.changed],
            "limitations_note": self.limitations_note,
        }
