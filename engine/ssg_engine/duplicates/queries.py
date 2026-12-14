"""Read-only parameterized SQLite queries for Phase 5 Duplicate File Detection."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ssg_engine.analytics.models import SessionNotFoundError
from ssg_engine.analytics.queries import validate_session_id
from ssg_engine.db.models import iso_to_datetime
from ssg_engine.duplicates.models import IncompleteSessionError


@dataclass(frozen=True, slots=True)
class CandidateFileRecord:
    """Snapshot file observation eligible for duplicate candidate inspection."""

    file_id: int
    name: str
    path: Path
    size_bytes: int
    modified_at: datetime | None


def fetch_completed_session(
    conn: sqlite3.Connection,
    scan_session_id: int,
) -> tuple[int, Path]:
    """Verify ``scan_session_id`` exists and has status ``'completed'``."""
    valid_id = validate_session_id(scan_session_id)
    row = conn.execute(
        "SELECT id, root_path, status FROM scan_sessions WHERE id = ?",
        (valid_id,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(f"Scan session not found: id={valid_id}")

    status = str(row["status"])
    if status != "completed":
        raise IncompleteSessionError(
            f"Scan session {valid_id} has status {status!r}; "
            "only 'completed' sessions can be analyzed for duplicates."
        )

    return int(row["id"]), Path(row["root_path"])


def query_session_file_counts(
    conn: sqlite3.Connection,
    scan_session_id: int,
) -> tuple[int, int]:
    """Return ``(total_files_in_session, empty_file_count)`` for ``scan_session_id``."""
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_files,
            COALESCE(SUM(CASE WHEN observed_size_bytes = 0 THEN 1 ELSE 0 END), 0) AS empty_files
        FROM scan_file_records
        WHERE scan_session_id = ?
        """,
        (scan_session_id,),
    ).fetchone()
    if row is None:
        return 0, 0
    return int(row["total_files"]), int(row["empty_files"])


def query_size_candidate_buckets(
    conn: sqlite3.Connection,
    scan_session_id: int,
    *,
    min_file_size_bytes: int,
) -> list[tuple[int, int]]:
    """Return ``(size_bytes, candidate_count)`` ordered largest-first for ``COUNT(*) > 1``."""
    rows = conn.execute(
        """
        SELECT
            observed_size_bytes AS size_bytes,
            COUNT(*) AS candidate_count
        FROM scan_file_records
        WHERE scan_session_id = ?
          AND observed_size_bytes >= ?
        GROUP BY observed_size_bytes
        HAVING COUNT(*) > 1
        ORDER BY observed_size_bytes DESC
        """,
        (scan_session_id, min_file_size_bytes),
    ).fetchall()
    return [(int(row["size_bytes"]), int(row["candidate_count"])) for row in rows]


def query_candidates_for_size(
    conn: sqlite3.Connection,
    scan_session_id: int,
    *,
    size_bytes: int,
) -> list[CandidateFileRecord]:
    """Fetch all candidate observations in ``scan_session_id`` with exact ``size_bytes``."""
    rows = conn.execute(
        """
        SELECT
            file_id,
            observed_name,
            observed_path,
            observed_size_bytes,
            observed_modified_at
        FROM scan_file_records
        WHERE scan_session_id = ?
          AND observed_size_bytes = ?
        ORDER BY observed_path ASC, id ASC
        """,
        (scan_session_id, size_bytes),
    ).fetchall()
    return [
        CandidateFileRecord(
            file_id=int(row["file_id"]),
            name=str(row["observed_name"]),
            path=Path(row["observed_path"]),
            size_bytes=int(row["observed_size_bytes"]),
            modified_at=iso_to_datetime(row["observed_modified_at"]),
        )
        for row in rows
    ]
