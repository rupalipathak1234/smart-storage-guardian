"""Read-only parameterized SQLite queries for Phase 6 Storage Recommendations."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ssg_engine.analytics.models import SessionNotFoundError
from ssg_engine.analytics.queries import supports_unixepoch_subsec, validate_session_id
from ssg_engine.db.models import iso_to_datetime
from ssg_engine.duplicates.models import IncompleteSessionError


@dataclass(frozen=True, slots=True)
class CompletedSessionSummary:
    """Validated metadata header for a completed scan session."""

    session_id: int
    root_path: Path
    total_files: int
    total_size_bytes: int


@dataclass(frozen=True, slots=True)
class OldFileCandidate:
    """File observation matching age and size criteria from ``observed_modified_at``."""

    file_id: int
    name: str
    path: Path
    extension: str
    size_bytes: int
    modified_at: datetime
    age_days: float


def fetch_completed_session_summary(
    conn: sqlite3.Connection,
    scan_session_id: int,
) -> CompletedSessionSummary:
    """Verify ``scan_session_id`` exists and has status ``'completed'``."""
    valid_id = validate_session_id(scan_session_id)
    row = conn.execute(
        """
        SELECT id, root_path, status, total_files, total_size_bytes
        FROM scan_sessions
        WHERE id = ?
        """,
        (valid_id,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(f"Scan session not found: id={valid_id}")

    status = str(row["status"])
    if status != "completed":
        raise IncompleteSessionError(
            f"Scan session {valid_id} has status {status!r}; "
            "only 'completed' sessions can be analyzed for recommendations."
        )

    return CompletedSessionSummary(
        session_id=int(row["id"]),
        root_path=Path(row["root_path"]),
        total_files=int(row["total_files"]),
        total_size_bytes=int(row["total_size_bytes"]),
    )


def query_old_files(
    conn: sqlite3.Connection,
    scan_session_id: int,
    *,
    reference_iso: str,
    min_age_days: int,
    min_size_bytes: int,
    limit: int,
) -> list[OldFileCandidate]:
    """Fetch oldest/largest files meeting ``age >= min_age_days`` via ``observed_modified_at``.

    Excludes rows where ``observed_modified_at`` is ``NULL`` or unparseable, as well
    as future timestamps (``age < 0``). Never inspects ``observed_accessed_at``.
    """
    if limit == 0:
        return []

    if supports_unixepoch_subsec():
        age_expr = "(unixepoch(:ref_iso, 'subsec') - unixepoch(observed_modified_at, 'subsec'))"
        valid_ts = (
            "observed_modified_at IS NOT NULL "
            "AND unixepoch(observed_modified_at, 'subsec') IS NOT NULL"
        )
    else:
        age_expr = "((julianday(:ref_iso) - julianday(observed_modified_at)) * 86400.0)"
        valid_ts = (
            "observed_modified_at IS NOT NULL AND julianday(observed_modified_at) IS NOT NULL"
        )

    sql = f"""
        SELECT
            file_id,
            observed_name,
            observed_path,
            observed_extension,
            observed_size_bytes,
            observed_modified_at,
            ({age_expr} / 86400.0) AS age_days
        FROM scan_file_records
        WHERE scan_session_id = :session_id
          AND observed_size_bytes >= :min_size_bytes
          AND {valid_ts}
          AND {age_expr} >= :min_age_seconds
        ORDER BY observed_size_bytes DESC, age_days DESC, observed_path ASC, id ASC
        LIMIT :limit
    """
    rows = conn.execute(
        sql,
        {
            "ref_iso": reference_iso,
            "session_id": scan_session_id,
            "min_size_bytes": min_size_bytes,
            "min_age_seconds": float(min_age_days * 86400),
            "limit": limit,
        },
    ).fetchall()

    results: list[OldFileCandidate] = []
    for row in rows:
        parsed_mtime = iso_to_datetime(row["observed_modified_at"])
        if parsed_mtime is None:
            continue
        results.append(
            OldFileCandidate(
                file_id=int(row["file_id"]),
                name=str(row["observed_name"]),
                path=Path(row["observed_path"]),
                extension=str(row["observed_extension"]),
                size_bytes=int(row["observed_size_bytes"]),
                modified_at=parsed_mtime,
                age_days=float(row["age_days"]),
            )
        )
    return results
