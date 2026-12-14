"""SQLite database manager with single-writer serialization and lifecycle safety."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from ssg_engine.db.exceptions import (
    DatabaseClosedError,
    DatabaseError,
    IntegrityConstraintError,
)
from ssg_engine.db.migrations import MIGRATIONS, Migration, MigrationRunner
from ssg_engine.db.models import MigrationRecord
from ssg_engine.db.paths import resolve_database_path


class DatabaseManager:
    """Manages a single serialized SQLite connection, WAL initialization, and migrations.

    Thread-safety model:
        The managed ``sqlite3.Connection`` is opened with ``check_same_thread=False``
        and ``isolation_level=None`` (explicit transaction control). All connection
        access, reads, and write transactions are serialized through an internal
        reentrant lock (``_lock``) so there is strictly one clear in-process database
        writer and no concurrent unsynchronized access to the underlying connection.
        Nested ``write_transaction()`` blocks on the same thread use SQLite
        ``SAVEPOINT``s so inner failures can roll back independently without
        corrupting the outer transaction. Calling ``close()`` releases the SQLite
        file handle cleanly; subsequent operations raise ``DatabaseClosedError``.
    """

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        migrations: Sequence[Migration] = MIGRATIONS,
        busy_timeout_ms: int = 5000,
    ) -> None:
        if isinstance(busy_timeout_ms, bool) or not isinstance(busy_timeout_ms, int):
            raise ValueError("busy_timeout_ms must be a non-negative integer.")
        if busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be a non-negative integer.")

        self._db_path = resolve_database_path(db_path)
        self._busy_timeout_ms = busy_timeout_ms
        self._migration_runner = MigrationRunner(migrations)
        self._lock = RLock()
        self._connection: sqlite3.Connection | None = None
        self._closed = False
        self._initialized = False
        self._read_only_depth = 0
        self._savepoint_depth = 0

    @property
    def db_path(self) -> Path:
        """Return the resolved filesystem path to the SQLite database file."""
        return self._db_path

    @property
    def is_closed(self) -> bool:
        """Return ``True`` once ``close()`` has been called."""
        with self._lock:
            return self._closed

    @property
    def is_initialized(self) -> bool:
        """Return ``True`` if ``initialize()`` has completed on this manager."""
        with self._lock:
            return self._initialized

    def initialize(self) -> list[MigrationRecord]:
        """Ensure the database file exists, configure WAL mode once, and apply migrations."""
        with self._lock:
            conn = self._get_or_open_connection()
            if self._read_only_depth > 0 or conn.in_transaction:
                raise DatabaseError(
                    "Cannot initialize database inside an active connection context."
                )

            if not self._initialized:
                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                    conn.execute("PRAGMA synchronous = NORMAL")
                except sqlite3.Error as exc:
                    raise DatabaseError(f"Failed to configure SQLite WAL mode: {exc}") from exc

            applied = self._migration_runner.apply_pending(conn)
            self._initialized = True
            return applied

    def get_schema_version(self) -> int:
        """Return the highest applied migration version after validating consistency."""
        with self.read_connection() as conn:
            return self._migration_runner.get_current_version(conn)

    def get_applied_migrations(self) -> list[MigrationRecord]:
        """Return all applied migration records in version order."""
        with self.read_connection() as conn:
            return self._migration_runner.get_applied_migrations(conn)

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        """Provide serialized, read-only (``PRAGMA query_only = ON``) access to SQLite."""
        with self._lock:
            conn = self._get_or_open_connection()
            entered_query_only = False
            if self._read_only_depth == 0:
                try:
                    conn.execute("PRAGMA query_only = ON")
                    entered_query_only = True
                except sqlite3.Error as exc:
                    raise DatabaseError(f"Failed to enable read-only mode: {exc}") from exc

            self._read_only_depth += 1
            try:
                yield conn
            except sqlite3.IntegrityError as exc:
                raise IntegrityConstraintError(str(exc)) from exc
            except sqlite3.Error as exc:
                raise DatabaseError(f"SQLite read operation failed: {exc}") from exc
            finally:
                self._read_only_depth -= 1
                if (
                    entered_query_only
                    and self._read_only_depth == 0
                    and not self._closed
                    and self._connection is not None
                ):
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("PRAGMA query_only = OFF")

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire the single writer lock and run inside ``BEGIN IMMEDIATE`` or ``SAVEPOINT``."""
        with self._lock:
            conn = self._get_or_open_connection()
            if self._read_only_depth > 0:
                raise DatabaseError(
                    "Cannot start a write_transaction inside an active read_connection."
                )

            if conn.in_transaction:
                yield from self._nested_savepoint(conn)
                return

            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise DatabaseError(f"Failed to begin write transaction: {exc}") from exc

            try:
                yield conn
            except sqlite3.IntegrityError as exc:
                self._safe_rollback(conn)
                raise IntegrityConstraintError(str(exc)) from exc
            except sqlite3.Error as exc:
                self._safe_rollback(conn)
                raise DatabaseError(f"SQLite write transaction failed: {exc}") from exc
            except BaseException:
                self._safe_rollback(conn)
                raise

            try:
                if conn.in_transaction:
                    conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._safe_rollback(conn)
                raise DatabaseError(f"Failed to commit write transaction: {exc}") from exc

    def _nested_savepoint(self, conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
        self._savepoint_depth += 1
        sp_name = f"ssg_sp_{self._savepoint_depth}"
        try:
            try:
                conn.execute(f"SAVEPOINT {sp_name}")
            except sqlite3.Error as exc:
                raise DatabaseError(f"Failed to create savepoint {sp_name}: {exc}") from exc

            try:
                yield conn
            except sqlite3.IntegrityError as exc:
                self._safe_rollback_savepoint(conn, sp_name)
                raise IntegrityConstraintError(str(exc)) from exc
            except sqlite3.Error as exc:
                self._safe_rollback_savepoint(conn, sp_name)
                raise DatabaseError(f"SQLite nested transaction failed: {exc}") from exc
            except BaseException:
                self._safe_rollback_savepoint(conn, sp_name)
                raise

            try:
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            except sqlite3.Error as exc:
                self._safe_rollback_savepoint(conn, sp_name)
                raise DatabaseError(f"Failed to release savepoint {sp_name}: {exc}") from exc
        finally:
            self._savepoint_depth -= 1

    def close(self) -> None:
        """Close the managed SQLite connection and prevent further operations."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._initialized = False
            if self._connection is not None:
                try:
                    self._connection.close()
                except sqlite3.Error as exc:
                    raise DatabaseError(f"Failed to close SQLite connection: {exc}") from exc
                finally:
                    self._connection = None

    def __enter__(self) -> DatabaseManager:
        self.initialize()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _get_or_open_connection(self) -> sqlite3.Connection:
        if self._closed:
            raise DatabaseClosedError(
                f"Cannot operate on closed DatabaseManager ({self._db_path})."
            )
        if self._connection is not None:
            return self._connection

        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                self._db_path,
                timeout=self._busy_timeout_ms / 1000.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute(f"PRAGMA busy_timeout = {int(self._busy_timeout_ms)}")
        except (sqlite3.Error, OSError) as exc:
            raise DatabaseError(
                f"Failed to open SQLite database at {self._db_path}: {exc}"
            ) from exc

        self._connection = conn
        return conn

    @staticmethod
    def _safe_rollback(conn: sqlite3.Connection) -> None:
        if conn.in_transaction:
            with contextlib.suppress(sqlite3.Error):
                conn.execute("ROLLBACK")

    @staticmethod
    def _safe_rollback_savepoint(conn: sqlite3.Connection, sp_name: str) -> None:
        if conn.in_transaction:
            with contextlib.suppress(sqlite3.Error):
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
