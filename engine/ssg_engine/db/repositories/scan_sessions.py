"""Repository for ``scan_sessions`` persistence."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from ssg_engine.db.exceptions import DatabaseError
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import (
    ScanSessionRecord,
    ScanStatus,
    iso_to_datetime,
    require_iso_datetime,
    require_non_empty_iso,
    require_row,
    utc_now,
)
from ssg_engine.db.paths import normalize_fs_path
from ssg_engine.db.repositories._base import execute_write

_TERMINAL_SCAN_STATUSES: frozenset[str] = frozenset({"completed", "cancelled", "failed"})


def _row_to_scan_session(row: sqlite3.Row) -> ScanSessionRecord:
    return ScanSessionRecord(
        id=int(row["id"]),
        root_path=Path(row["root_path"]),
        status=row["status"],
        started_at=require_iso_datetime(row["started_at"], "scan_sessions.started_at"),
        completed_at=iso_to_datetime(row["completed_at"]),
        total_files=int(row["total_files"]),
        total_folders=int(row["total_folders"]),
        total_size_bytes=int(row["total_size_bytes"]),
        skipped_symlinks=int(row["skipped_symlinks"]),
        error_count=int(row["error_count"]),
        duration_seconds=float(row["duration_seconds"]),
        error_message=row["error_message"],
    )


class ScanSessionsRepository:
    """Parameterized CRUD and lifecycle operations for ``scan_sessions``."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    def create(
        self,
        root_path: str | Path,
        *,
        status: ScanStatus = "running",
        started_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ScanSessionRecord:
        """Insert a new scan session row and return the persisted record."""
        normalized_root = normalize_fs_path(root_path)
        started_iso = require_non_empty_iso(started_at or utc_now(), "started_at")
        root_str = str(normalized_root)

        def _insert(c: sqlite3.Connection) -> ScanSessionRecord:
            row = require_row(
                c.execute(
                    """
                    INSERT INTO scan_sessions (root_path, status, started_at)
                    VALUES (?, ?, ?)
                    RETURNING *
                    """,
                    (root_str, status, started_iso),
                ).fetchone(),
                "scan_sessions.create",
            )
            return _row_to_scan_session(row)

        return execute_write(self._db, conn, _insert)

    def complete(
        self,
        session_id: int,
        *,
        status: ScanStatus = "completed",
        completed_at: datetime | None = None,
        total_files: int = 0,
        total_folders: int = 0,
        total_size_bytes: int = 0,
        skipped_symlinks: int = 0,
        error_count: int = 0,
        duration_seconds: float = 0.0,
        error_message: str | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ScanSessionRecord:
        """Finalize a ``running`` scan session with terminal status and summary counts."""
        if status not in _TERMINAL_SCAN_STATUSES:
            raise ValueError(
                f"Completion status must be one of {sorted(_TERMINAL_SCAN_STATUSES)}, "
                f"got {status!r}."
            )
        for name, value in (
            ("total_files", total_files),
            ("total_folders", total_folders),
            ("total_size_bytes", total_size_bytes),
            ("skipped_symlinks", skipped_symlinks),
            ("error_count", error_count),
            ("duration_seconds", duration_seconds),
        ):
            if value < 0:
                raise ValueError(f"{name} must be zero or positive, got {value}.")

        finished_iso = require_non_empty_iso(completed_at or utc_now(), "completed_at")

        def _update(c: sqlite3.Connection) -> ScanSessionRecord:
            existing = c.execute(
                "SELECT status FROM scan_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if existing is None:
                raise DatabaseError(f"Scan session not found: id={session_id}")

            current_status = str(existing["status"])
            if current_status != "running":
                raise DatabaseError(
                    f"Scan session {session_id} cannot transition from "
                    f"{current_status!r} to {status!r}."
                )

            row = require_row(
                c.execute(
                    """
                    UPDATE scan_sessions
                    SET status = ?,
                        completed_at = ?,
                        total_files = ?,
                        total_folders = ?,
                        total_size_bytes = ?,
                        skipped_symlinks = ?,
                        error_count = ?,
                        duration_seconds = ?,
                        error_message = ?
                    WHERE id = ?
                    RETURNING *
                    """,
                    (
                        status,
                        finished_iso,
                        total_files,
                        total_folders,
                        total_size_bytes,
                        skipped_symlinks,
                        error_count,
                        duration_seconds,
                        error_message,
                        session_id,
                    ),
                ).fetchone(),
                "scan_sessions.complete",
            )
            return _row_to_scan_session(row)

        return execute_write(self._db, conn, _update)

    def get_by_id(self, session_id: int) -> ScanSessionRecord | None:
        """Fetch a scan session by surrogate ID, or ``None`` if absent."""
        with self._db.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM scan_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            return _row_to_scan_session(row) if row is not None else None

    def list_recent(self, *, limit: int = 20) -> list[ScanSessionRecord]:
        """Return recent scan sessions ordered newest first."""
        if limit < 0:
            raise ValueError("limit must be zero or positive.")
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM scan_sessions
                ORDER BY started_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [_row_to_scan_session(row) for row in rows]
