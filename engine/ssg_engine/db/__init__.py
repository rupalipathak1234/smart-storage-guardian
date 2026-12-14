"""SQLite persistence layer for Smart Storage Guardian."""

from ssg_engine.db.exceptions import (
    DatabaseClosedError,
    DatabaseError,
    IntegrityConstraintError,
    MigrationError,
)
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.migrations import MIGRATIONS, Migration, MigrationRunner
from ssg_engine.db.models import (
    FileRecord,
    MigrationRecord,
    ScanFileRecord,
    ScanSessionRecord,
    ScanStatus,
)
from ssg_engine.db.paths import get_default_database_path, resolve_database_path
from ssg_engine.db.repositories import (
    FilesRepository,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
)

__all__ = [
    "MIGRATIONS",
    "DatabaseClosedError",
    "DatabaseError",
    "DatabaseManager",
    "FileRecord",
    "FilesRepository",
    "IntegrityConstraintError",
    "Migration",
    "MigrationError",
    "MigrationRecord",
    "MigrationRunner",
    "ScanFileRecord",
    "ScanFileRecordsRepository",
    "ScanSessionRecord",
    "ScanSessionsRepository",
    "ScanStatus",
    "get_default_database_path",
    "resolve_database_path",
]
