"""Repository for ``files`` persistence with conservative provisional matching."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from ssg_engine.core.models import FileEntry
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import (
    FileRecord,
    datetime_to_iso,
    iso_to_datetime,
    require_iso_datetime,
    require_non_empty_iso,
    require_row,
    utc_now,
)
from ssg_engine.db.paths import normalize_fs_path
from ssg_engine.db.repositories._base import execute_write


def _row_to_file_record(row: sqlite3.Row) -> FileRecord:
    return FileRecord(
        id=int(row["id"]),
        name=str(row["name"]),
        path=Path(row["path"]),
        extension=str(row["extension"]),
        size_bytes=int(row["size_bytes"]),
        created_at=iso_to_datetime(row["created_at"]),
        modified_at=iso_to_datetime(row["modified_at"]),
        accessed_at=iso_to_datetime(row["accessed_at"]),
        first_seen_at=require_iso_datetime(row["first_seen_at"], "files.first_seen_at"),
        last_seen_at=require_iso_datetime(row["last_seen_at"], "files.last_seen_at"),
    )


class FilesRepository:
    """Parameterized persistence operations for surrogate-keyed ``files`` records.

    Identity note:
        In Phase 2 (before NTFS file IDs or content hashes are collected),
        ``resolve_or_create_provisional`` matches on ``(path, size_bytes, modified_at)``
        strictly as a provisional heuristic. It does not guarantee file identity if a
        file is replaced in-place with identical size and timestamp, or moved/renamed.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    def create(
        self,
        entry: FileEntry,
        *,
        seen_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> FileRecord:
        """Insert a new ``files`` row and return the persisted ``FileRecord``."""
        now_iso = require_non_empty_iso(seen_at or utc_now(), "seen_at")
        return execute_write(
            self._db,
            conn,
            lambda c: self._insert_row(c, entry, now_iso),
        )

    def create_batch(
        self,
        entries: Sequence[FileEntry],
        *,
        seen_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> list[FileRecord]:
        """Insert a batch of ``FileEntry`` records in a single write transaction."""
        if not entries:
            return []
        now_iso = require_non_empty_iso(seen_at or utc_now(), "seen_at")
        return execute_write(
            self._db,
            conn,
            lambda c: [self._insert_row(c, entry, now_iso) for entry in entries],
        )

    def resolve_or_create_provisional(
        self,
        entry: FileEntry,
        *,
        seen_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> FileRecord:
        """Provisionally reuse a matching ``files`` row or insert a new one.

        Matches conservatively on ``(path, size_bytes, modified_at)``; if size or
        modification timestamp changed (or no prior match exists), a new ``files`` row
        is created rather than mutating prior history.
        """
        now_iso = require_non_empty_iso(seen_at or utc_now(), "seen_at")
        return execute_write(
            self._db,
            conn,
            lambda c: self._resolve_single(c, entry, now_iso),
        )

    def resolve_or_create_provisional_batch(
        self,
        entries: Sequence[FileEntry],
        *,
        seen_at: datetime | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> list[FileRecord]:
        """Provisionally resolve or create a batch of ``FileEntry`` records atomically."""
        if not entries:
            return []
        now_iso = require_non_empty_iso(seen_at or utc_now(), "seen_at")
        return execute_write(
            self._db,
            conn,
            lambda c: [self._resolve_single(c, entry, now_iso) for entry in entries],
        )

    def get_by_id(self, file_id: int) -> FileRecord | None:
        """Fetch a file record by surrogate ID, or ``None`` if absent."""
        with self._db.read_connection() as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE id = ?",
                (file_id,),
            ).fetchone()
            return _row_to_file_record(row) if row is not None else None

    def find_by_path(self, path: str | Path) -> list[FileRecord]:
        """Return all file records currently associated with normalized ``path``, newest first."""
        path_str = str(normalize_fs_path(path))
        with self._db.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM files
                WHERE path = ?
                ORDER BY last_seen_at DESC, id DESC
                """,
                (path_str,),
            ).fetchall()
            return [_row_to_file_record(row) for row in rows]

    @staticmethod
    def _insert_row(
        conn: sqlite3.Connection,
        entry: FileEntry,
        seen_iso: str,
    ) -> FileRecord:
        normalized_path = str(normalize_fs_path(entry.path))
        row = require_row(
            conn.execute(
                """
                INSERT INTO files (
                    name, path, extension, size_bytes,
                    created_at, modified_at, accessed_at,
                    first_seen_at, last_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING *
                """,
                (
                    entry.name,
                    normalized_path,
                    entry.extension,
                    entry.size_bytes,
                    datetime_to_iso(entry.created_at),
                    datetime_to_iso(entry.modified_at),
                    datetime_to_iso(entry.accessed_at),
                    seen_iso,
                    seen_iso,
                ),
            ).fetchone(),
            "files.insert",
        )
        return _row_to_file_record(row)

    @classmethod
    def _resolve_single(
        cls,
        conn: sqlite3.Connection,
        entry: FileEntry,
        seen_iso: str,
    ) -> FileRecord:
        path_str = str(normalize_fs_path(entry.path))
        modified_iso = datetime_to_iso(entry.modified_at)
        accessed_iso = datetime_to_iso(entry.accessed_at)

        existing = conn.execute(
            """
            SELECT id FROM files
            WHERE path = ? AND size_bytes = ? AND modified_at IS ?
            ORDER BY last_seen_at DESC, id DESC
            LIMIT 1
            """,
            (path_str, entry.size_bytes, modified_iso),
        ).fetchone()

        if existing is None:
            return cls._insert_row(conn, entry, seen_iso)

        updated = require_row(
            conn.execute(
                """
                UPDATE files
                SET last_seen_at = ?,
                    accessed_at = COALESCE(?, accessed_at)
                WHERE id = ?
                RETURNING *
                """,
                (seen_iso, accessed_iso, int(existing["id"])),
            ).fetchone(),
            "files.update_last_seen",
        )
        return _row_to_file_record(updated)
