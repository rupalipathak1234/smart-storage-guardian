"""Read-only recursive filesystem scanner powered by ``os.scandir``."""

from __future__ import annotations

import os
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from ssg_engine.core.models import (
    CancellationToken,
    FileEntry,
    ScanError,
    ScanResult,
)


def _optional_timestamp_to_utc(epoch_seconds: float | None) -> datetime | None:
    """Convert an optional POSIX timestamp to UTC, returning ``None`` if unavailable or invalid."""
    if epoch_seconds is None:
        return None
    try:
        return datetime.fromtimestamp(epoch_seconds, tz=UTC)
    except (OSError, OverflowError, ValueError):
        return None


def _is_link_or_junction(entry: os.DirEntry[str]) -> bool:
    """Return ``True`` if the directory entry is a symlink or a Windows junction."""
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)
    return bool(is_junction is not None and is_junction())


def _is_path_link_or_junction(path: Path) -> bool:
    """Return ``True`` if ``path`` is currently a symlink or a Windows junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction is not None and is_junction(path))


def _build_file_entry(entry: os.DirEntry[str]) -> FileEntry:
    """Build a ``FileEntry`` from a directory entry without following links or reading contents."""
    stat_result = entry.stat(follow_symlinks=False)
    birthtime: float | None = getattr(stat_result, "st_birthtime", None)
    mtime: float | None = getattr(stat_result, "st_mtime", None)
    atime: float | None = getattr(stat_result, "st_atime", None)

    return FileEntry(
        name=entry.name,
        path=Path(entry.path).absolute(),
        extension=Path(entry.name).suffix.lower(),
        size_bytes=stat_result.st_size,
        created_at=_optional_timestamp_to_utc(birthtime),
        modified_at=_optional_timestamp_to_utc(mtime),
        accessed_at=_optional_timestamp_to_utc(atime),
    )


class FileScanner:
    """Read-only directory scanner using iterative traversal and ``os.scandir``.

    The scanner never modifies, opens, or deletes files, skips symbolic links and
    Windows junctions, records inaccessible paths as non-fatal ``ScanError`` entries,
    and supports cooperative cancellation via ``CancellationToken``.
    """

    def scan(
        self,
        root_path: str | Path,
        *,
        cancellation_token: CancellationToken | None = None,
    ) -> ScanResult:
        """Recursively scan ``root_path`` and collect metadata for all accessible files.

        Args:
            root_path: Target directory path to scan.
            cancellation_token: Optional cooperative cancellation token.

        Returns:
            A ``ScanResult`` containing collected ``FileEntry`` items, totals, and errors.

        Raises:
            ValueError: If ``root_path`` is empty or whitespace-only.
            FileNotFoundError: If ``root_path`` does not exist.
            NotADirectoryError: If ``root_path`` exists but is not a directory.
        """
        resolved_root = self._validate_root(root_path)
        started = time.perf_counter()

        result = ScanResult(root_path=resolved_root)
        pending_dirs: deque[Path] = deque([resolved_root])

        while pending_dirs:
            if self._is_cancelled(cancellation_token):
                result.cancelled = True
                break

            current_dir = pending_dirs.popleft()
            self._scan_directory(
                current_dir=current_dir,
                is_subdirectory=current_dir != resolved_root,
                pending_dirs=pending_dirs,
                result=result,
                cancellation_token=cancellation_token,
            )

            if result.cancelled:
                break

        result.duration_seconds = time.perf_counter() - started
        return result

    @staticmethod
    def _validate_root(root_path: str | Path) -> Path:
        """Resolve and validate that ``root_path`` is an existing directory."""
        if isinstance(root_path, str) and not root_path.strip():
            raise ValueError("Directory path must not be empty.")
        candidate = Path(root_path).expanduser()
        if not candidate.exists():
            raise FileNotFoundError(f"Directory does not exist: {candidate}")
        if not candidate.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {candidate}")
        return candidate.resolve()

    @staticmethod
    def _is_cancelled(cancellation_token: CancellationToken | None) -> bool:
        """Return ``True`` when a provided cancellation token has been triggered."""
        return cancellation_token is not None and cancellation_token.is_cancelled

    @staticmethod
    def _record_error(result: ScanResult, path: Path, exc: BaseException) -> None:
        """Append a structured ``ScanError`` to ``result.errors``."""
        result.errors.append(
            ScanError(
                path=path,
                error_type=type(exc).__name__,
                message=str(exc),
            )
        )

    def _scan_directory(
        self,
        *,
        current_dir: Path,
        is_subdirectory: bool,
        pending_dirs: deque[Path],
        result: ScanResult,
        cancellation_token: CancellationToken | None,
    ) -> None:
        """Scan a single directory level with ``os.scandir``.

        Note on TOCTOU limitation:
            For queued subdirectories, we defensively re-check whether the path
            became a symbolic link or Windows junction before opening it with
            ``os.scandir``. Because Python's ``os.scandir`` on Windows accepts a
            path rather than a reparse-safe directory handle, a narrow TOCTOU race
            window remains between this re-check and ``os.scandir`` opening the
            directory.
        """
        if is_subdirectory:
            try:
                if _is_path_link_or_junction(current_dir):
                    if result.total_folders > 0:
                        result.total_folders -= 1
                    result.skipped_symlinks += 1
                    return
            except OSError as exc:
                self._record_error(result, current_dir, exc)
                return

        try:
            with os.scandir(current_dir) as entries:
                while True:
                    if self._is_cancelled(cancellation_token):
                        result.cancelled = True
                        return

                    try:
                        entry = next(entries)
                    except StopIteration:
                        break
                    except OSError as exc:
                        self._record_error(result, current_dir, exc)
                        break

                    if self._is_cancelled(cancellation_token):
                        result.cancelled = True
                        return

                    self._process_entry(
                        entry=entry,
                        pending_dirs=pending_dirs,
                        result=result,
                    )
        except OSError as exc:
            self._record_error(result, current_dir, exc)

    def _process_entry(
        self,
        *,
        entry: os.DirEntry[str],
        pending_dirs: deque[Path],
        result: ScanResult,
    ) -> None:
        """Classify a single directory entry and collect metadata or queue subdirectory."""
        entry_path = Path(entry.path).absolute()
        try:
            if _is_link_or_junction(entry):
                result.skipped_symlinks += 1
                return

            if entry.is_dir(follow_symlinks=False):
                result.total_folders += 1
                pending_dirs.append(entry_path)
                return

            if entry.is_file(follow_symlinks=False):
                file_entry = _build_file_entry(entry)
                result.files.append(file_entry)
                result.total_files += 1
                result.total_size_bytes += file_entry.size_bytes
        except OSError as exc:
            self._record_error(result, entry_path, exc)


def scan_directory(
    root_path: str | Path,
    *,
    cancellation_token: CancellationToken | None = None,
) -> ScanResult:
    """Convenience wrapper to scan ``root_path`` using ``FileScanner``."""
    return FileScanner().scan(root_path, cancellation_token=cancellation_token)
