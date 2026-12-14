"""Read-only Duplicate File Detection Engine for Smart Storage Guardian."""

from ssg_engine.duplicates.detector import DuplicateDetector
from ssg_engine.duplicates.hasher import (
    DEFAULT_CHUNK_SIZE,
    DEFAULT_PARTIAL_CHUNK_SIZE,
    FileHasher,
    FileHashResult,
    FileModifiedDuringHashError,
    PhysicalIdentityChangedError,
    SnapshotMismatchError,
    SymlinkOrReparsePointError,
    UnsafeFileError,
)
from ssg_engine.duplicates.models import (
    DuplicateDetectionError,
    DuplicateDetectionReport,
    DuplicateFileEntry,
    DuplicateFileError,
    DuplicateGroup,
    DuplicateProgress,
    DuplicateStage,
    IncompleteSessionError,
)

__all__ = [
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_PARTIAL_CHUNK_SIZE",
    "DuplicateDetectionError",
    "DuplicateDetectionReport",
    "DuplicateDetector",
    "DuplicateFileEntry",
    "DuplicateFileError",
    "DuplicateGroup",
    "DuplicateProgress",
    "DuplicateStage",
    "FileHashResult",
    "FileHasher",
    "FileModifiedDuringHashError",
    "IncompleteSessionError",
    "PhysicalIdentityChangedError",
    "SnapshotMismatchError",
    "SymlinkOrReparsePointError",
    "UnsafeFileError",
]
