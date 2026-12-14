"""Typed database record models and timestamp helpers for Smart Storage Guardian."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from ssg_engine.db.exceptions import DatabaseError

ScanStatus = Literal["running", "completed", "cancelled", "failed"]


def require_row(row: sqlite3.Row | None, context: str) -> sqlite3.Row:
    """Ensure a query returned a row, raising ``DatabaseError`` otherwise."""
    if row is None:
        raise DatabaseError(f"Expected database row for {context}, got None.")
    return row


def require_iso_datetime(value: str | None, field_name: str) -> datetime:
    """Parse a required ISO-8601 timestamp column, raising ``DatabaseError`` if invalid."""
    parsed = iso_to_datetime(value)
    if parsed is None:
        raise DatabaseError(f"Required timestamp column '{field_name}' is NULL or missing.")
    return parsed


def require_non_empty_iso(value: datetime | None, field_name: str) -> str:
    """Serialize a required ``datetime`` to ISO-8601 UTC, raising ``DatabaseError`` if None."""
    serialized = datetime_to_iso(value)
    if serialized is None:
        raise DatabaseError(f"Required timestamp '{field_name}' must not be None.")
    return serialized


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(tz=UTC)


def datetime_to_iso(value: datetime | None) -> str | None:
    """Serialize a ``datetime`` as an ISO-8601 UTC string, or return ``None``."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def iso_to_datetime(value: str | None) -> datetime | None:
    """Parse an optional ISO-8601 timestamp string into a UTC ``datetime``."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class MigrationRecord:
    """Represents an applied schema migration entry in ``schema_migrations``."""

    version: int
    name: str
    applied_at: datetime


@dataclass(frozen=True, slots=True)
class ScanSessionRecord:
    """Represents a persisted row from ``scan_sessions``."""

    id: int
    root_path: Path
    status: ScanStatus
    started_at: datetime
    completed_at: datetime | None
    total_files: int
    total_folders: int
    total_size_bytes: int
    skipped_symlinks: int
    error_count: int
    duration_seconds: float
    error_message: str | None


@dataclass(frozen=True, slots=True)
class FileRecord:
    """Represents a persisted surrogate-keyed row from ``files``."""

    id: int
    name: str
    path: Path
    extension: str
    size_bytes: int
    created_at: datetime | None
    modified_at: datetime | None
    accessed_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True, slots=True)
class ScanFileRecord:
    """Represents a per-scan file observation row from ``scan_file_records``."""

    id: int
    scan_session_id: int
    file_id: int
    observed_name: str
    observed_path: Path
    observed_extension: str
    observed_size_bytes: int
    observed_created_at: datetime | None
    observed_modified_at: datetime | None
    observed_accessed_at: datetime | None
    recorded_at: datetime
