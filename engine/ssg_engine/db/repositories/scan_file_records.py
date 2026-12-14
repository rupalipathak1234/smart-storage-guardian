"""Repository for ``scan_file_records`` associating scans with observed files."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from ssg_engine.core.models import FileEntry
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import (
    ScanFileRecord,
    datetime_to_iso,
    iso_to_datetime,
    require_iso_datetime,
    require_non_empty_iso,
    require_row,
    utc_now,
)
from ssg_engine.db.paths import normalize_fs_path
from ssg_engine.db.repositories._base import execute_write


def _row_to_scan_file_record(row: sqlite3.Row) -> ScanFileRecord:
    return ScanFileRecord(
        id=int(row["id"]),
        scan_session_id=int(row["scan_session_id"]),
        file_id=int(row["file_id"]),
        observed_name=str(row["observed_name"]),
        observed_path=Path(row["observed_path"]),
        observed_extension=str(row["observed_extension"]),
        observed_size_bytes=int(row["observed_size_bytes"]),
        observed_created_at=iso_to_datetime(row["observed_created_at"]),
        observed_modified_at=iso_to_datetime(row["observed_modified_at"]),
        observed_accessed_at=iso_to_datetime(row["observed_accessed_at"]),
        recorded_at=require_iso_datetime(row["recorded_at"], "scan_file_records.recorded_at"),
    )


class ScanFileRecordsRepository:
    """Associates ``files`` with ``scan_sessions`` and preserves exact per-scan snapshots."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    def create(
        self,
        scan_session_id: int,
        file_id: int,
        entry: FileEntry,
        *,
        recorded_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> ScanFileRecord:
        """Record a single file observation for ``scan_session_id``."""
        now_iso = require_non_empty_iso(recorded_at or utc_now(), "recorded_at")

        def _insert(c: sqlite3.Connection) -> ScanFileRecord:
            row = require_row(
                c.execute(
                    """
                    INSERT INTO scan_file_records (
                        scan_session_id, file_id,
                        observed_name, observed_path, observed_extension, observed_size_bytes,
                        observed_created_at, observed_modified_at, observed_accessed_at,
                        recorded_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING *
                    """,
                    self._entry_params(scan_session_id, file_id, entry, now_iso),
                ).fetchone(),
                "scan_file_records.create",
            )
            return _row_to_scan_file_record(row)

        return execute_write(self._db, conn, _insert)

    def create_batch(
        self,
        scan_session_id: int,
        observations: Sequence[tuple[int, FileEntry]],
        *,
        recorded_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        """Batch-insert scan file observation rows within one transaction."""
        if not observations:
            return 0
        now_iso = require_non_empty_iso(recorded_at or utc_now(), "recorded_at")
        params = [
            self._entry_params(scan_session_id, file_id, entry, now_iso)
            for file_id, entry in observations
        ]

        def _insert_many(c: sqlite3.Connection) -> int:
            cursor = c.executemany(
                """
                INSERT INTO scan_file_records (
                    scan_session_id, file_id,
                    observed_name, observed_path, observed_extension, observed_size_bytes,
                    observed_created_at, observed_modified_at, observed_accessed_at,
                    recorded_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params,
            )
            return int(cursor.rowcount)

        return execute_write(self._db, conn, _insert_many)

    def list_by_session(
        self,
        scan_session_id: int,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[ScanFileRecord]:
        """List file observation snapshots for a given scan session."""
        if offset < 0:
            raise ValueError("offset must be zero or positive.")
        if limit is not None and limit < 0:
            raise ValueError("limit must be zero or positive.")

        with self._db.read_connection() as conn:
            if limit is None:
                rows = conn.execute(
                    """
                    SELECT * FROM scan_file_records
                    WHERE scan_session_id = ?
                    ORDER BY id ASC
                    """,
                    (scan_session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM scan_file_records
                    WHERE scan_session_id = ?
                    ORDER BY id ASC
                    LIMIT ? OFFSET ?
                    """,
                    (scan_session_id, limit, offset),
                ).fetchall()
            return [_row_to_scan_file_record(row) for row in rows]

    def list_by_file(self, file_id: int) -> list[ScanFileRecord]:
        """List all historical scan observations associated with ``file_id``."""
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM scan_file_records
                WHERE file_id = ?
                ORDER BY recorded_at ASC, id ASC
                """,
                (file_id,),
            ).fetchall()
            return [_row_to_scan_file_record(row) for row in rows]

    def count_by_session(self, scan_session_id: int) -> int:
        """Return the number of recorded file observations for ``scan_session_id``."""
        with self._db.read_connection() as conn:
            row = require_row(
                conn.execute(
                    "SELECT COUNT(*) FROM scan_file_records WHERE scan_session_id = ?",
                    (scan_session_id,),
                ).fetchone(),
                "scan_file_records.count_by_session",
            )
            return int(row[0])

    @staticmethod
    def _entry_params(
        scan_session_id: int,
        file_id: int,
        entry: FileEntry,
        recorded_iso: str,
    ) -> tuple[object, ...]:
        normalized_path = str(normalize_fs_path(entry.path))
        return (
            scan_session_id,
            file_id,
            entry.name,
            normalized_path,
            entry.extension,
            entry.size_bytes,
            datetime_to_iso(entry.created_at),
            datetime_to_iso(entry.modified_at),
            datetime_to_iso(entry.accessed_at),
            recorded_iso,
        )
