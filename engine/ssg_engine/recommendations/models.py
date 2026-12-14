"""Typed data models, enums, and configuration for Phase 6 Storage Recommendations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from ssg_engine.duplicates.models import DuplicateFileError, DuplicateGroup

DEFAULT_LARGE_FILE_MIN_BYTES = 100 * 1024 * 1024  # 100 MiB
DEFAULT_LARGE_FILE_MEDIUM_BYTES = 256 * 1024 * 1024  # 256 MiB
DEFAULT_LARGE_FILE_HIGH_BYTES = 1024 * 1024 * 1024  # 1 GiB

DEFAULT_OLD_FILE_MIN_AGE_DAYS = 180
DEFAULT_OLD_FILE_HIGH_AGE_DAYS = 365
DEFAULT_OLD_FILE_MIN_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_OLD_FILE_SIGNIFICANT_BYTES = 100 * 1024 * 1024  # 100 MiB

DEFAULT_DUPLICATE_MEDIUM_BYTES = 50 * 1024 * 1024  # 50 MiB
DEFAULT_DUPLICATE_HIGH_BYTES = 250 * 1024 * 1024  # 250 MiB

DEFAULT_HEAVY_CATEGORY_MIN_BYTES = 100 * 1024 * 1024  # 100 MiB
DEFAULT_HEAVY_FOLDER_MIN_BYTES = 100 * 1024 * 1024  # 100 MiB


class RecommendationError(Exception):
    """Base exception for Phase 6 storage recommendation errors."""


class RecommendationCategory(StrEnum):
    """Supported read-only storage recommendation categories."""

    LARGE_FILES = "large_files"
    OLD_FILES = "old_files"
    DUPLICATE_FILES = "duplicate_files"
    STORAGE_HEAVY_CATEGORIES = "storage_heavy_categories"
    STORAGE_HEAVY_FOLDERS = "storage_heavy_folders"


class RecommendationPriority(StrEnum):
    """Deterministic storage-review importance level (never deletion safety)."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ConfidenceLevel(StrEnum):
    """Reliability level of the underlying evidence supporting a recommendation."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def _validate_int_threshold(value: int, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        comparator = "positive" if minimum >= 1 else "non-negative"
        raise ValueError(f"{name} must be a {comparator} integer (>= {minimum}).")
    return value


def _validate_share(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not (0.0 <= value <= 1.0):
        raise ValueError(f"{name} must be a float between 0.0 and 1.0 inclusive.")
    return float(value)


@dataclass(frozen=True, slots=True)
class RecommendationConfig:
    """Configurable, validated thresholds governing Phase 6 recommendation rules."""

    large_file_min_bytes: int = DEFAULT_LARGE_FILE_MIN_BYTES
    large_file_medium_bytes: int = DEFAULT_LARGE_FILE_MEDIUM_BYTES
    large_file_high_bytes: int = DEFAULT_LARGE_FILE_HIGH_BYTES
    large_file_max_items: int = 20

    old_file_min_age_days: int = DEFAULT_OLD_FILE_MIN_AGE_DAYS
    old_file_high_age_days: int = DEFAULT_OLD_FILE_HIGH_AGE_DAYS
    old_file_min_bytes: int = DEFAULT_OLD_FILE_MIN_BYTES
    old_file_significant_bytes: int = DEFAULT_OLD_FILE_SIGNIFICANT_BYTES
    old_file_max_items: int = 20

    duplicate_medium_bytes: int = DEFAULT_DUPLICATE_MEDIUM_BYTES
    duplicate_high_bytes: int = DEFAULT_DUPLICATE_HIGH_BYTES
    duplicate_max_groups: int = 50

    heavy_category_min_bytes: int = DEFAULT_HEAVY_CATEGORY_MIN_BYTES
    heavy_category_min_share: float = 0.15
    heavy_category_medium_share: float = 0.25
    heavy_category_high_share: float = 0.50

    heavy_folder_min_bytes: int = DEFAULT_HEAVY_FOLDER_MIN_BYTES
    heavy_folder_min_share: float = 0.15
    heavy_folder_medium_share: float = 0.20
    heavy_folder_high_share: float = 0.40
    heavy_folder_max_items: int = 15
    heavy_folder_max_depth: int | None = None

    def __post_init__(self) -> None:
        _validate_int_threshold(self.large_file_min_bytes, "large_file_min_bytes", minimum=1)
        _validate_int_threshold(
            self.large_file_medium_bytes,
            "large_file_medium_bytes",
            minimum=self.large_file_min_bytes,
        )
        _validate_int_threshold(
            self.large_file_high_bytes,
            "large_file_high_bytes",
            minimum=self.large_file_medium_bytes,
        )
        _validate_int_threshold(self.large_file_max_items, "large_file_max_items", minimum=0)

        _validate_int_threshold(self.old_file_min_age_days, "old_file_min_age_days", minimum=1)
        _validate_int_threshold(
            self.old_file_high_age_days,
            "old_file_high_age_days",
            minimum=self.old_file_min_age_days,
        )
        _validate_int_threshold(self.old_file_min_bytes, "old_file_min_bytes", minimum=0)
        _validate_int_threshold(
            self.old_file_significant_bytes,
            "old_file_significant_bytes",
            minimum=self.old_file_min_bytes,
        )
        _validate_int_threshold(self.old_file_max_items, "old_file_max_items", minimum=0)

        _validate_int_threshold(self.duplicate_medium_bytes, "duplicate_medium_bytes", minimum=1)
        _validate_int_threshold(
            self.duplicate_high_bytes,
            "duplicate_high_bytes",
            minimum=self.duplicate_medium_bytes,
        )
        _validate_int_threshold(self.duplicate_max_groups, "duplicate_max_groups", minimum=0)

        _validate_int_threshold(
            self.heavy_category_min_bytes, "heavy_category_min_bytes", minimum=1
        )
        min_cat = _validate_share(self.heavy_category_min_share, "heavy_category_min_share")
        med_cat = _validate_share(self.heavy_category_medium_share, "heavy_category_medium_share")
        high_cat = _validate_share(self.heavy_category_high_share, "heavy_category_high_share")
        if med_cat < min_cat or high_cat < med_cat:
            raise ValueError(
                "Category shares must satisfy min_share <= medium_share <= high_share."
            )

        _validate_int_threshold(self.heavy_folder_min_bytes, "heavy_folder_min_bytes", minimum=1)
        min_dir = _validate_share(self.heavy_folder_min_share, "heavy_folder_min_share")
        med_dir = _validate_share(self.heavy_folder_medium_share, "heavy_folder_medium_share")
        high_dir = _validate_share(self.heavy_folder_high_share, "heavy_folder_high_share")
        if med_dir < min_dir or high_dir < med_dir:
            raise ValueError("Folder shares must satisfy min_share <= medium_share <= high_share.")
        _validate_int_threshold(self.heavy_folder_max_items, "heavy_folder_max_items", minimum=0)
        if self.heavy_folder_max_depth is not None:
            _validate_int_threshold(
                self.heavy_folder_max_depth, "heavy_folder_max_depth", minimum=1
            )


@dataclass(frozen=True, slots=True)
class RecommendationEvidence:
    """Observed metrics and triggered rule criteria backing a recommendation."""

    rule_name: str
    threshold_description: str
    observed_bytes: int
    total_scanned_bytes: int
    share_of_scanned_bytes: float | None
    item_count: int | None
    criteria_matched: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "rule_name": self.rule_name,
            "threshold_description": self.threshold_description,
            "observed_bytes": self.observed_bytes,
            "total_scanned_bytes": self.total_scanned_bytes,
            "share_of_scanned_bytes": (
                round(self.share_of_scanned_bytes, 6)
                if self.share_of_scanned_bytes is not None
                else None
            ),
            "item_count": self.item_count,
            "criteria_matched": list(self.criteria_matched),
        }


@dataclass(frozen=True, slots=True)
class Recommendation:
    """Explainable, read-only storage review recommendation."""

    recommendation_id: str
    category: RecommendationCategory
    priority: RecommendationPriority
    title: str
    explanation: str
    evidence: RecommendationEvidence
    affected_paths: tuple[Path, ...]
    affected_groups: tuple[DuplicateGroup, ...]
    total_observed_bytes: int
    estimated_recoverable_bytes: int | None
    confidence: ConfidenceLevel
    uncertainty_note: str | None
    generated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "recommendation_id": self.recommendation_id,
            "category": self.category.value,
            "priority": self.priority.value,
            "title": self.title,
            "explanation": self.explanation,
            "evidence": self.evidence.to_dict(),
            "affected_paths": [str(p) for p in self.affected_paths],
            "affected_groups": [g.to_dict() for g in self.affected_groups],
            "total_observed_bytes": self.total_observed_bytes,
            "estimated_recoverable_bytes": self.estimated_recoverable_bytes,
            "confidence": self.confidence.value,
            "uncertainty_note": self.uncertainty_note,
            "generated_at": self.generated_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class RecommendationReport:
    """Complete or partial recommendation report for a completed scan session."""

    scan_session_id: int
    root_path: Path
    generated_at: datetime
    cancelled: bool
    duplicate_detection_complete: bool
    total_scanned_files: int
    total_scanned_bytes: int
    recommendations: tuple[Recommendation, ...]
    confirmed_duplicate_recoverable_bytes: int
    has_uncertain_duplicate_estimates: bool
    missing_modified_timestamp_files: int
    missing_modified_timestamp_bytes: int
    duplicate_detection_errors: tuple[DuplicateFileError, ...]
    methodology_note: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible primitives."""
        return {
            "scan_session_id": self.scan_session_id,
            "root_path": str(self.root_path),
            "generated_at": self.generated_at.isoformat(),
            "cancelled": self.cancelled,
            "duplicate_detection_complete": self.duplicate_detection_complete,
            "total_scanned_files": self.total_scanned_files,
            "total_scanned_bytes": self.total_scanned_bytes,
            "recommendation_count": len(self.recommendations),
            "confirmed_duplicate_recoverable_bytes": self.confirmed_duplicate_recoverable_bytes,
            "has_uncertain_duplicate_estimates": self.has_uncertain_duplicate_estimates,
            "missing_modified_timestamp_files": self.missing_modified_timestamp_files,
            "missing_modified_timestamp_bytes": self.missing_modified_timestamp_bytes,
            "duplicate_detection_error_count": len(self.duplicate_detection_errors),
            "duplicate_detection_errors": [
                err.to_dict() for err in self.duplicate_detection_errors
            ],
            "methodology_note": self.methodology_note,
            "recommendations": [rec.to_dict() for rec in self.recommendations],
        }
