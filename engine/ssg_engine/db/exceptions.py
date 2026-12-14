"""Database-specific exceptions for Smart Storage Guardian."""

from __future__ import annotations


class DatabaseError(Exception):
    """Base exception for all database and persistence failures."""


class DatabaseClosedError(DatabaseError):
    """Raised when an operation is attempted on a closed ``DatabaseManager``."""


class MigrationError(DatabaseError):
    """Raised when applying or verifying schema migrations fails."""


class IntegrityConstraintError(DatabaseError):
    """Raised when a SQLite integrity or foreign key constraint is violated."""
