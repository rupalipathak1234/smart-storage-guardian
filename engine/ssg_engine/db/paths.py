"""Database path resolution and safety checks for Smart Storage Guardian."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME_WINDOWS = "SmartStorageGuardian"
APP_DIR_NAME_POSIX = "smart-storage-guardian"
DEFAULT_DB_FILENAME = "ssg.db"

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent


def get_default_database_path() -> Path:
    """Return the default per-user local application data path for the SQLite database."""
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_dir = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return (base_dir / APP_DIR_NAME_WINDOWS / DEFAULT_DB_FILENAME).resolve()

    if sys.platform == "darwin":
        base_dir = Path.home() / "Library" / "Application Support"
        return (base_dir / APP_DIR_NAME_WINDOWS / DEFAULT_DB_FILENAME).resolve()

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base_dir = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return (base_dir / APP_DIR_NAME_POSIX / DEFAULT_DB_FILENAME).resolve()


def normalize_fs_path(path: str | Path) -> Path:
    """Normalize and resolve a filesystem path without requiring it to exist."""
    if isinstance(path, str) and not path.strip():
        raise ValueError("Path must not be empty.")
    return Path(path).expanduser().resolve(strict=False)


def resolve_database_path(db_path: str | Path | None = None) -> Path:
    """Resolve and validate the target SQLite database file path.

    Args:
        db_path: Optional explicit database path for development or tests. When
            ``None``, resolves to the user's local application data directory.

    Returns:
        Absolute, resolved filesystem ``Path`` to the SQLite database file.

    Raises:
        ValueError: If ``db_path`` is empty/whitespace, uses ``:memory:``, points
            to an existing directory, or resolves inside the ``ssg_engine`` package tree.
    """
    if db_path is None:
        resolved = get_default_database_path()
    else:
        raw_str = str(db_path).strip()
        if not raw_str:
            raise ValueError("Database path must not be empty.")
        lowered = raw_str.lower()
        if lowered == ":memory:" or lowered.startswith("file::memory:"):
            raise ValueError(
                "In-memory SQLite databases (':memory:') are not supported; "
                "provide a filesystem path."
            )
        candidate = Path(db_path).expanduser()
        resolved = candidate.resolve(strict=False)

    if resolved.exists() and resolved.is_dir():
        raise ValueError(f"Database path must be a file, not a directory: {resolved}")

    if resolved.is_relative_to(_PACKAGE_ROOT):
        raise ValueError(
            f"Database must not be stored inside the ssg_engine package source: {resolved}"
        )

    return resolved
