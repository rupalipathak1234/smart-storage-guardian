"""Versioned, atomic SQLite schema migrations for Smart Storage Guardian."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from ssg_engine.db.exceptions import MigrationError
from ssg_engine.db.models import (
    MigrationRecord,
    require_iso_datetime,
    require_non_empty_iso,
    utc_now,
)

_CREATE_SCHEMA_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
""".strip()


@dataclass(frozen=True, slots=True)
class Migration:
    """Single versioned schema migration composed of transactional SQL statements."""

    version: int
    name: str
    statements: tuple[str, ...]


MIGRATION_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE scan_sessions (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        root_path        TEXT NOT NULL,
        status           TEXT NOT NULL
            CHECK (status IN ('running', 'completed', 'cancelled', 'failed')),
        started_at       TEXT NOT NULL,
        completed_at     TEXT,
        total_files      INTEGER NOT NULL DEFAULT 0 CHECK (total_files >= 0),
        total_folders    INTEGER NOT NULL DEFAULT 0 CHECK (total_folders >= 0),
        total_size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (total_size_bytes >= 0),
        skipped_symlinks INTEGER NOT NULL DEFAULT 0 CHECK (skipped_symlinks >= 0),
        error_count      INTEGER NOT NULL DEFAULT 0 CHECK (error_count >= 0),
        duration_seconds REAL NOT NULL DEFAULT 0.0 CHECK (duration_seconds >= 0.0),
        error_message    TEXT
    )
    """.strip(),
    """
    CREATE TABLE files (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT NOT NULL,
        path          TEXT NOT NULL,
        extension     TEXT NOT NULL,
        size_bytes    INTEGER NOT NULL CHECK (size_bytes >= 0),
        created_at    TEXT,
        modified_at   TEXT,
        accessed_at   TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at  TEXT NOT NULL
    )
    """.strip(),
    """
    CREATE TABLE scan_file_records (
        id                   INTEGER PRIMARY KEY AUTOINCREMENT,
        scan_session_id      INTEGER NOT NULL,
        file_id              INTEGER NOT NULL,
        observed_name        TEXT NOT NULL,
        observed_path        TEXT NOT NULL,
        observed_extension   TEXT NOT NULL,
        observed_size_bytes  INTEGER NOT NULL CHECK (observed_size_bytes >= 0),
        observed_created_at  TEXT,
        observed_modified_at TEXT,
        observed_accessed_at TEXT,
        recorded_at          TEXT NOT NULL,
        UNIQUE (scan_session_id, file_id),
        FOREIGN KEY (scan_session_id) REFERENCES scan_sessions(id) ON DELETE CASCADE,
        FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
    )
    """.strip(),
    "CREATE INDEX idx_scan_sessions_started_at ON scan_sessions (started_at DESC)",
    "CREATE INDEX idx_files_path ON files (path)",
    "CREATE INDEX idx_files_extension ON files (extension)",
    "CREATE INDEX idx_files_size_bytes ON files (size_bytes)",
    "CREATE INDEX idx_scan_file_records_session ON scan_file_records (scan_session_id)",
    "CREATE INDEX idx_scan_file_records_file ON scan_file_records (file_id)",
    (
        "CREATE INDEX idx_scan_file_records_session_path "
        "ON scan_file_records (scan_session_id, observed_path)"
    ),
)

MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="initial_schema",
        statements=MIGRATION_V1_STATEMENTS,
    ),
)


class MigrationRunner:
    """Applies ordered versioned migrations atomically within explicit transactions."""

    def __init__(self, migrations: Sequence[Migration] = MIGRATIONS) -> None:
        self._migrations = self._validate_migrations(migrations)

    @staticmethod
    def _validate_migrations(migrations: Sequence[Migration]) -> tuple[Migration, ...]:
        ordered = tuple(sorted(migrations, key=lambda m: m.version))
        seen_versions: set[int] = set()
        for migration in ordered:
            if migration.version <= 0:
                raise MigrationError(
                    f"Migration version must be a positive integer, got {migration.version}."
                )
            if migration.version in seen_versions:
                raise MigrationError(f"Duplicate migration version detected: {migration.version}.")
            if not migration.statements:
                raise MigrationError(
                    f"Migration v{migration.version} ({migration.name}) has no SQL statements."
                )
            seen_versions.add(migration.version)
        return ordered

    def get_applied_migrations(self, conn: sqlite3.Connection) -> list[MigrationRecord]:
        """Return applied migrations ordered by ascending version."""
        try:
            table_exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
            ).fetchone()
            if table_exists is None:
                return []

            rows = conn.execute(
                "SELECT version, name, applied_at FROM schema_migrations ORDER BY version ASC"
            ).fetchall()
        except sqlite3.Error as exc:
            raise MigrationError(f"Failed to query applied migrations: {exc}") from exc

        records: list[MigrationRecord] = []
        for row in rows:
            parsed_at = require_iso_datetime(row["applied_at"], "schema_migrations.applied_at")
            records.append(
                MigrationRecord(
                    version=int(row["version"]),
                    name=str(row["name"]),
                    applied_at=parsed_at,
                )
            )
        return records

    @staticmethod
    def _get_pragma_user_version(conn: sqlite3.Connection) -> int:
        try:
            row = conn.execute("PRAGMA user_version").fetchone()
        except sqlite3.Error as exc:
            raise MigrationError(f"Failed to read PRAGMA user_version: {exc}") from exc
        if row is None:
            raise MigrationError("Failed to read PRAGMA user_version: empty result.")
        return int(row[0])

    def _validate_version_state(
        self,
        conn: sqlite3.Connection,
        applied: Sequence[MigrationRecord],
    ) -> int:
        schema_version = applied[-1].version if applied else 0
        pragma_version = self._get_pragma_user_version(conn)
        if pragma_version != schema_version:
            raise MigrationError(
                f"Schema version mismatch: schema_migrations={schema_version}, "
                f"PRAGMA user_version={pragma_version}."
            )

        max_supported = self._migrations[-1].version if self._migrations else 0
        if schema_version > max_supported:
            raise MigrationError(
                f"Unsupported database schema version {schema_version}; "
                f"highest supported version is {max_supported}."
            )
        return schema_version

    def get_current_version(self, conn: sqlite3.Connection) -> int:
        """Return the highest applied migration version after verifying consistency."""
        applied = self.get_applied_migrations(conn)
        return self._validate_version_state(conn, applied)

    def apply_pending(self, conn: sqlite3.Connection) -> list[MigrationRecord]:
        """Apply all pending migrations atomically.

        Each migration's DDL statements, ``schema_migrations`` insert, and
        ``PRAGMA user_version`` update execute within a single ``BEGIN IMMEDIATE``
        transaction so any failure rolls back completely.
        """
        if conn.in_transaction:
            raise MigrationError("Cannot apply migrations inside an existing transaction.")

        applied_before = self.get_applied_migrations(conn)
        self._validate_version_state(conn, applied_before)

        self._ensure_migrations_table(conn)
        applied_list = self.get_applied_migrations(conn)
        self._validate_version_state(conn, applied_list)

        known_by_version = {m.version: m for m in self._migrations}
        for existing in applied_list:
            expected = known_by_version.get(existing.version)
            if expected is None:
                raise MigrationError(
                    f"Database contains unknown applied migration v{existing.version} "
                    f"({existing.name!r})."
                )
            if expected.name != existing.name:
                raise MigrationError(
                    f"Migration v{existing.version} name mismatch: "
                    f"database has {existing.name!r}, expected {expected.name!r}."
                )

        applied_versions = {m.version for m in applied_list}
        newly_applied: list[MigrationRecord] = []

        for migration in self._migrations:
            if migration.version in applied_versions:
                continue

            record = self._apply_single(conn, migration)
            newly_applied.append(record)

        return newly_applied

    @staticmethod
    def _rollback_quietly(conn: sqlite3.Connection) -> None:
        if conn.in_transaction:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("ROLLBACK")

    @classmethod
    def _ensure_migrations_table(cls, conn: sqlite3.Connection) -> None:
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(_CREATE_SCHEMA_MIGRATIONS_SQL)
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            cls._rollback_quietly(conn)
            raise MigrationError(f"Failed to initialize schema_migrations table: {exc}") from exc
        except BaseException:
            cls._rollback_quietly(conn)
            raise

    @classmethod
    def _apply_single(cls, conn: sqlite3.Connection, migration: Migration) -> MigrationRecord:
        applied_at = utc_now()
        applied_iso = require_non_empty_iso(applied_at, "schema_migrations.applied_at")

        try:
            conn.execute("BEGIN IMMEDIATE")
            for statement in migration.statements:
                conn.execute(statement)

            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (migration.version, migration.name, applied_iso),
            )
            # PRAGMA user_version does not accept bound parameters in SQLite;
            # migration.version is validated as a positive int in _validate_migrations.
            conn.execute(f"PRAGMA user_version = {int(migration.version)}")
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            cls._rollback_quietly(conn)
            raise MigrationError(
                f"Failed to apply migration v{migration.version} ({migration.name}): {exc}"
            ) from exc
        except BaseException:
            cls._rollback_quietly(conn)
            raise

        return MigrationRecord(
            version=migration.version,
            name=migration.name,
            applied_at=applied_at,
        )
