"""End-to-end scan orchestration service integrating FileScanner and SQLite."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ssg_engine.core.models import CancellationToken, FileEntry, ScanError, ScanResult
from ssg_engine.db.exceptions import DatabaseClosedError
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import ScanSessionRecord, ScanStatus, utc_now
from ssg_engine.db.repositories.files import FilesRepository
from ssg_engine.db.repositories.scan_file_records import ScanFileRecordsRepository
from ssg_engine.db.repositories.scan_sessions import ScanSessionsRepository
from ssg_engine.scanner.file_scanner import FileScanner

_logger = logging.getLogger(__name__)
_MAX_ERROR_MESSAGE_LENGTH = 500


class _PersistenceCancelledError(Exception):
    """Internal control-flow exception to roll back Transaction 2 cleanly on cancel."""


@dataclass(frozen=True, slots=True)
class ScanReport:
    """Structured summary returned by ``ScanService.run_scan``.

    Attributes:
        session: Finalized ``ScanSessionRecord`` from ``scan_sessions``.
        root_path: Resolved root directory scanned.
        status: Final session status (``"completed"`` or ``"cancelled"``).
        total_files: Finalized file count persisted in ``scan_sessions``.
        total_folders: Directory count discovered during scanning.
        total_size_bytes: Finalized byte total persisted in ``scan_sessions``.
        skipped_symlinks: Count of symbolic links / Windows junctions skipped.
        discovered_files: Number of files discovered by the scanner prior to persistence.
        discovered_size_bytes: Total bytes across discovered files prior to persistence.
        persisted_files: Number of file observation records persisted for this scan.
        persisted_size_bytes: Total bytes across persisted file records for this scan.
        batches_processed: Number of persistence batches committed.
        errors: Non-fatal filesystem ``ScanError`` items encountered while scanning.
        cancelled: ``True`` if cancelled during either scanning or persistence.
        cancelled_during_scan: ``True`` if cancellation stopped filesystem scanning.
        cancelled_during_persistence: ``True`` if cancellation aborted SQLite persistence.
        duration_seconds: Total end-to-end scan + persistence duration in seconds.
    """

    session: ScanSessionRecord
    root_path: Path
    status: ScanStatus
    total_files: int
    total_folders: int
    total_size_bytes: int
    skipped_symlinks: int
    discovered_files: int
    discovered_size_bytes: int
    persisted_files: int
    persisted_size_bytes: int
    batches_processed: int
    errors: tuple[ScanError, ...]
    cancelled: bool
    cancelled_during_scan: bool
    cancelled_during_persistence: bool
    duration_seconds: float

    def to_dict(self) -> dict[str, Any]:
        """Serialize the report into JSON-compatible primitives."""
        return {
            "session_id": self.session.id,
            "root_path": str(self.root_path),
            "status": self.status,
            "total_files": self.total_files,
            "total_folders": self.total_folders,
            "total_size_bytes": self.total_size_bytes,
            "skipped_symlinks": self.skipped_symlinks,
            "discovered_files": self.discovered_files,
            "discovered_size_bytes": self.discovered_size_bytes,
            "persisted_files": self.persisted_files,
            "persisted_size_bytes": self.persisted_size_bytes,
            "batches_processed": self.batches_processed,
            "error_count": len(self.errors),
            "errors": [err.to_dict() for err in self.errors],
            "cancelled": self.cancelled,
            "cancelled_during_scan": self.cancelled_during_scan,
            "cancelled_during_persistence": self.cancelled_during_persistence,
            "duration_seconds": round(self.duration_seconds, 6),
        }


def _require_dependency(
    obj: object,
    name: str,
    required_methods: tuple[str, ...],
    required_attrs: tuple[str, ...] = (),
) -> None:
    if obj is None:
        raise TypeError(f"{name} must not be None.")
    for method_name in required_methods:
        if not callable(getattr(obj, method_name, None)):
            raise TypeError(f"{name} must implement callable '{method_name}'.")
    for attr_name in required_attrs:
        if not hasattr(obj, attr_name):
            raise TypeError(f"{name} must expose attribute '{attr_name}'.")


def _validate_root_directory(root_path: str | Path) -> Path:
    if isinstance(root_path, str) and not root_path.strip():
        raise ValueError("Directory path must not be empty.")
    candidate = Path(root_path).expanduser()
    if not candidate.exists():
        raise FileNotFoundError(f"Directory does not exist: {candidate}")
    if not candidate.is_dir():
        raise NotADirectoryError(f"Path is not a directory: {candidate}")
    return candidate.resolve()


def _format_error_message(
    exc: BaseException,
    *,
    max_length: int = _MAX_ERROR_MESSAGE_LENGTH,
) -> str:
    detail = str(exc).strip()
    raw = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    if len(raw) <= max_length:
        return raw
    return f"{raw[: max_length - 3]}..."


def _check_persistence_cancelled(
    scan_result: ScanResult,
    cancellation_token: CancellationToken | None,
) -> None:
    if (
        not scan_result.cancelled
        and cancellation_token is not None
        and cancellation_token.is_cancelled
    ):
        raise _PersistenceCancelledError


class ScanService:
    """Orchestrates read-only filesystem scanning and atomic SQLite persistence.

    Memory behavior note:
        Phase 1's ``FileScanner.scan()`` materializes all discovered ``FileEntry``
        objects in ``ScanResult.files`` (``O(total_files)`` memory). ``ScanService``
        iterates ``scan_result.files`` in slices of ``batch_size`` so persistence
        adds only ``O(batch_size)`` temporary allocation overhead instead of copying
        the full list, though total scan memory remains ``O(total_files)`` until a
        streaming scanner is introduced in a future phase.
    """

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        scanner: FileScanner | None = None,
        sessions_repo: ScanSessionsRepository | None = None,
        files_repo: FilesRepository | None = None,
        records_repo: ScanFileRecordsRepository | None = None,
        batch_size: int = 500,
    ) -> None:
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer.")

        _require_dependency(
            db_manager,
            "db_manager",
            ("initialize", "write_transaction"),
            ("is_closed", "is_initialized"),
        )

        resolved_scanner = scanner if scanner is not None else FileScanner()
        resolved_sessions = (
            sessions_repo if sessions_repo is not None else ScanSessionsRepository(db_manager)
        )
        resolved_files = files_repo if files_repo is not None else FilesRepository(db_manager)
        resolved_records = (
            records_repo if records_repo is not None else ScanFileRecordsRepository(db_manager)
        )

        _require_dependency(resolved_scanner, "scanner", ("scan",))
        _require_dependency(resolved_sessions, "sessions_repo", ("create", "complete"))
        _require_dependency(resolved_files, "files_repo", ("resolve_or_create_provisional_batch",))
        _require_dependency(resolved_records, "records_repo", ("create_batch",))

        self._db = db_manager
        self._scanner = resolved_scanner
        self._sessions = resolved_sessions
        self._files = resolved_files
        self._records = resolved_records
        self._batch_size = batch_size

    @property
    def batch_size(self) -> int:
        """Return the configured batch size used for SQLite persistence."""
        return self._batch_size

    def run_scan(
        self,
        root_path: str | Path,
        *,
        cancellation_token: CancellationToken | None = None,
    ) -> ScanReport:
        """Execute a read-only scan of ``root_path`` and persist results atomically.

        Transaction lifecycle:
            1. Validate ``root_path`` and ensure the database is initialized.
            2. Create a ``scan_sessions`` row with status ``'running'`` (Txn 1).
            3. Run ``FileScanner.scan`` without holding any SQLite transaction or lock.
            4. Persist ``files`` and ``scan_file_records`` in ``batch_size`` chunks and
               finalize the session within one atomic ``write_transaction()`` (Txn 2).
               Any batch error rolls back all chunks; a recovery transaction marks the
               session ``'failed'`` while preserving the original exception if recovery
               itself fails.
        """
        resolved_root = _validate_root_directory(root_path)
        if self._db.is_closed:
            db_location = getattr(self._db, "db_path", "<closed>")
            raise DatabaseClosedError(f"Cannot run scan on closed DatabaseManager ({db_location}).")
        if not self._db.is_initialized:
            self._db.initialize()

        started_perf = time.perf_counter()
        session = self._sessions.create(resolved_root, status="running", started_at=utc_now())

        try:
            scan_result = self._scanner.scan(
                resolved_root,
                cancellation_token=cancellation_token,
            )
        except BaseException as scan_exc:
            elapsed = time.perf_counter() - started_perf
            self._finalize_failed_session(
                session_id=session.id,
                elapsed=elapsed,
                exc=scan_exc,
                scan_result=None,
            )
            raise

        try:
            (
                final_session,
                persisted_files,
                persisted_size_bytes,
                batches_processed,
            ) = self._persist_scan_atomically(
                session_id=session.id,
                scan_result=scan_result,
                cancellation_token=cancellation_token,
                started_perf=started_perf,
            )
        except _PersistenceCancelledError:
            elapsed = time.perf_counter() - started_perf
            cancelled_session = self._finalize_cancelled_persistence_session(
                session_id=session.id,
                elapsed=elapsed,
                scan_result=scan_result,
            )
            return ScanReport(
                session=cancelled_session,
                root_path=scan_result.root_path,
                status=cancelled_session.status,
                total_files=0,
                total_folders=scan_result.total_folders,
                total_size_bytes=0,
                skipped_symlinks=scan_result.skipped_symlinks,
                discovered_files=len(scan_result.files),
                discovered_size_bytes=scan_result.total_size_bytes,
                persisted_files=0,
                persisted_size_bytes=0,
                batches_processed=0,
                errors=tuple(scan_result.errors),
                cancelled=True,
                cancelled_during_scan=scan_result.cancelled,
                cancelled_during_persistence=True,
                duration_seconds=elapsed,
            )
        except BaseException as persist_exc:
            elapsed = time.perf_counter() - started_perf
            self._finalize_failed_session(
                session_id=session.id,
                elapsed=elapsed,
                exc=persist_exc,
                scan_result=scan_result,
            )
            raise

        total_elapsed = time.perf_counter() - started_perf
        return ScanReport(
            session=final_session,
            root_path=scan_result.root_path,
            status=final_session.status,
            total_files=persisted_files,
            total_folders=scan_result.total_folders,
            total_size_bytes=persisted_size_bytes,
            skipped_symlinks=scan_result.skipped_symlinks,
            discovered_files=len(scan_result.files),
            discovered_size_bytes=scan_result.total_size_bytes,
            persisted_files=persisted_files,
            persisted_size_bytes=persisted_size_bytes,
            batches_processed=batches_processed,
            errors=tuple(scan_result.errors),
            cancelled=scan_result.cancelled,
            cancelled_during_scan=scan_result.cancelled,
            cancelled_during_persistence=False,
            duration_seconds=total_elapsed,
        )

    def _persist_scan_atomically(
        self,
        *,
        session_id: int,
        scan_result: ScanResult,
        cancellation_token: CancellationToken | None,
        started_perf: float,
    ) -> tuple[ScanSessionRecord, int, int, int]:
        entries = scan_result.files
        total_entries = len(entries)
        if scan_result.total_files != total_entries:
            raise ValueError(
                f"Inconsistent ScanResult: total_files={scan_result.total_files} "
                f"does not match len(files)={total_entries}."
            )

        observed_at = utc_now()
        persisted_count = 0
        persisted_size = 0
        batches_processed = 0

        with self._db.write_transaction() as conn:
            # Handle zero-file scans or cancellations arriving right after scan() returns.
            _check_persistence_cancelled(scan_result, cancellation_token)

            for offset in range(0, total_entries, self._batch_size):
                _check_persistence_cancelled(scan_result, cancellation_token)

                chunk: list[FileEntry] = entries[offset : offset + self._batch_size]
                file_records = self._files.resolve_or_create_provisional_batch(
                    chunk,
                    seen_at=observed_at,
                    conn=conn,
                )
                observations = list(zip((record.id for record in file_records), chunk, strict=True))
                inserted = self._records.create_batch(
                    session_id,
                    observations,
                    recorded_at=observed_at,
                    conn=conn,
                )
                persisted_count += inserted
                persisted_size += sum(entry.size_bytes for entry in chunk)
                batches_processed += 1

            # Recheck cancellation after the final batch and immediately before commit.
            _check_persistence_cancelled(scan_result, cancellation_token)

            if persisted_count != total_entries:
                raise ValueError(
                    f"Persisted record count mismatch: expected {total_entries}, "
                    f"inserted {persisted_count}."
                )

            target_status: ScanStatus = "cancelled" if scan_result.cancelled else "completed"
            elapsed = time.perf_counter() - started_perf
            final_session = self._sessions.complete(
                session_id,
                status=target_status,
                completed_at=utc_now(),
                total_files=persisted_count,
                total_folders=scan_result.total_folders,
                total_size_bytes=persisted_size,
                skipped_symlinks=scan_result.skipped_symlinks,
                error_count=len(scan_result.errors),
                duration_seconds=elapsed,
                conn=conn,
            )

        return final_session, persisted_count, persisted_size, batches_processed

    def _finalize_cancelled_persistence_session(
        self,
        *,
        session_id: int,
        elapsed: float,
        scan_result: ScanResult,
    ) -> ScanSessionRecord:
        try:
            return self._sessions.complete(
                session_id,
                status="cancelled",
                completed_at=utc_now(),
                total_files=0,
                total_folders=scan_result.total_folders,
                total_size_bytes=0,
                skipped_symlinks=scan_result.skipped_symlinks,
                error_count=len(scan_result.errors),
                duration_seconds=elapsed,
                error_message=(
                    "Scan cancelled during persistence; partial batch writes rolled back."
                ),
            )
        except BaseException as recovery_exc:
            if isinstance(recovery_exc, DatabaseClosedError):
                _logger.error(
                    "Persistence rolled back after cancellation for scan session %s, "
                    "but DatabaseManager is closed; session may remain in 'running' state: %s",
                    session_id,
                    recovery_exc,
                )
            else:
                _logger.error(
                    "Persistence rolled back after cancellation for scan session %s, "
                    "but failed to finalize session as 'cancelled' (%s: %s); "
                    "session may remain in 'running' state.",
                    session_id,
                    type(recovery_exc).__name__,
                    recovery_exc,
                )
            recovery_exc.add_note(
                f"Persistence writes were rolled back after cancellation, but scan session "
                f"{session_id} could not be marked 'cancelled' and may remain 'running'."
            )
            raise

    def _finalize_failed_session(
        self,
        *,
        session_id: int,
        elapsed: float,
        exc: BaseException,
        scan_result: ScanResult | None,
    ) -> None:
        """Attempt to mark a ``running`` session as ``failed`` without masking ``exc``."""
        try:
            self._sessions.complete(
                session_id,
                status="failed",
                completed_at=utc_now(),
                total_files=0,
                total_folders=scan_result.total_folders if scan_result is not None else 0,
                total_size_bytes=0,
                skipped_symlinks=scan_result.skipped_symlinks if scan_result is not None else 0,
                error_count=len(scan_result.errors) if scan_result is not None else 0,
                duration_seconds=elapsed,
                error_message=_format_error_message(exc),
            )
        except BaseException as recovery_exc:
            if isinstance(recovery_exc, DatabaseClosedError):
                _logger.error(
                    "Cannot mark scan session %s as failed after %s (%s) because "
                    "DatabaseManager is closed; session may remain in 'running' state: %s",
                    session_id,
                    type(exc).__name__,
                    exc,
                    recovery_exc,
                )
                exc.add_note(
                    f"Recovery failure: DatabaseManager is closed; scan session {session_id} "
                    f"could not be marked 'failed' and may remain 'running' ({recovery_exc})."
                )
            else:
                _logger.error(
                    "Failed to mark scan session %s as failed after %s (%s): %s; "
                    "session may remain in 'running' state.",
                    session_id,
                    type(exc).__name__,
                    exc,
                    recovery_exc,
                )
                exc.add_note(
                    f"Recovery failure: could not mark scan session {session_id} as failed "
                    f"({type(recovery_exc).__name__}: {recovery_exc}); "
                    "session may remain 'running'."
                )
