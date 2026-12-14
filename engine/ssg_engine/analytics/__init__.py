"""Offline read-only Storage Analytics package for Smart Storage Guardian."""

from ssg_engine.analytics.categories import (
    DEFAULT_CATEGORY_EXTENSIONS,
    STORAGE_CATEGORIES,
    CategoryMapper,
)
from ssg_engine.analytics.engine import (
    DEFAULT_AGE_THRESHOLDS_DAYS,
    StorageAnalyticsEngine,
)
from ssg_engine.analytics.models import (
    AgeAnalysisReport,
    AgeBucket,
    AmbiguousPathError,
    AnalyticsError,
    CategoryStat,
    ChangedObservation,
    ExtensionStat,
    FileObservationSummary,
    FolderStat,
    FolderStorageReport,
    LargestFileEntry,
    SessionComparisonReport,
    SessionNotFoundError,
)

__all__ = [
    "DEFAULT_AGE_THRESHOLDS_DAYS",
    "DEFAULT_CATEGORY_EXTENSIONS",
    "STORAGE_CATEGORIES",
    "AgeAnalysisReport",
    "AgeBucket",
    "AmbiguousPathError",
    "AnalyticsError",
    "CategoryMapper",
    "CategoryStat",
    "ChangedObservation",
    "ExtensionStat",
    "FileObservationSummary",
    "FolderStat",
    "FolderStorageReport",
    "LargestFileEntry",
    "SessionComparisonReport",
    "SessionNotFoundError",
    "StorageAnalyticsEngine",
]
