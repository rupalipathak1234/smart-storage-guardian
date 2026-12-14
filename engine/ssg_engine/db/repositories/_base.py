"""Shared helpers for SQLite repositories."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from ssg_engine.db.exceptions import DatabaseError, IntegrityConstraintError
from ssg_engine.db.manager import DatabaseManager


def require_active_transaction(conn: sqlite3.Connection) -> None:
    """Ensure an externally supplied connection is currently inside a transaction."""
    if not conn.in_transaction:
        raise DatabaseError(
            "External connection must have an active write transaction "
            "(use DatabaseManager.write_transaction())."
        )


def execute_write[T](
    db_manager: DatabaseManager,
    conn: sqlite3.Connection | None,
    operation: Callable[[sqlite3.Connection], T],
) -> T:
    """Execute a write operation inside ``conn`` (verified active) or a new write transaction."""
    if conn is not None:
        require_active_transaction(conn)
        try:
            return operation(conn)
        except sqlite3.IntegrityError as exc:
            raise IntegrityConstraintError(str(exc)) from exc
        except sqlite3.Error as exc:
            raise DatabaseError(f"SQLite write operation failed: {exc}") from exc

    with db_manager.write_transaction() as txn_conn:
        return operation(txn_conn)
