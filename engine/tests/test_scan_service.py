"""Integration and unit tests for Phase 3 ScanService orchestration."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from ssg_engine import CancellationToken, FileEntry, FileScanner, ScanReport, ScanService
from ssg_engine.core.models import ScanResult
from ssg_engine.db import (
    DatabaseClosedError,
    DatabaseError,
    DatabaseManager,
    FilesRepository,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def test_successful_scan_and_persistence(tmp_path: Path) -> None:
    """ScanService scans a directory, persists metadata, and returns a ScanReport."""
    target = tmp_path / "target"
    sub = target / "nested"
    sub.mkdir(parents=True)
    (target / "a.txt").write_text("alpha", encoding="utf-8")
    (sub / "b.json").write_text('{"k": 1}', encoding="utf-8")
    (sub / "empty.bin").write_bytes(b"")

    db_file = tmp_path / "db" / "ssg.db"
    with DatabaseManager(db_file) as db:
        service = ScanService(db, batch_size=2)
        report = service.run_scan(target)

        assert isinstance(report, ScanReport)
        assert report.status == "completed"
        assert report.cancelled is False
        assert report.cancelled_during_scan is False
        assert report.cancelled_during_persistence is False
        assert report.total_files == 3
        assert report.discovered_files == 3
        assert report.persisted_files == 3
        assert report.total_folders == 1
        assert report.total_size_bytes == 5 + 8 + 0
        assert report.discovered_size_bytes == 5 + 8 + 0
        assert report.persisted_size_bytes == 5 + 8 + 0
        assert report.batches_processed == 2
        assert report.errors == ()

        payload = json.loads(json.dumps(report.to_dict()))
        assert payload["status"] == "completed"
        assert payload["discovered_files"] == 3
        assert payload["persisted_files"] == 3
        assert payload["discovered_size_bytes"] == 13
        assert payload["persisted_size_bytes"] == 13
        assert payload["session_id"] == report.session.id

        sessions_repo = ScanSessionsRepository(db)
        records_repo = ScanFileRecordsRepository(db)
        session = sessions_repo.get_by_id(report.session.id)
        assert session is not None
        assert session.status == "completed"
        assert session.total_files == 3
        assert records_repo.count_by_session(session.id) == 3


def test_empty_directory_scan_and_persistence(tmp_path: Path) -> None:
    """Scanning an empty directory creates a completed session with zero file records."""
    empty_dir = tmp_path / "empty_root"
    empty_dir.mkdir()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(db).run_scan(empty_dir)

        assert report.status == "completed"
        assert report.total_files == 0
        assert report.persisted_files == 0
        assert report.total_folders == 0
        assert report.total_size_bytes == 0
        assert report.batches_processed == 0
        assert ScanFileRecordsRepository(db).count_by_session(report.session.id) == 0


def test_repeated_scan_and_historical_snapshots(tmp_path: Path) -> None:
    """Repeated scans preserve historical snapshots and reuse unchanged file IDs provisionally."""
    target = tmp_path / "workspace"
    target.mkdir()
    stable = target / "stable.txt"
    changing = target / "changing.txt"
    stable.write_text("unchanged", encoding="utf-8")
    changing.write_text("v1", encoding="utf-8")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        service = ScanService(db)
        report1 = service.run_scan(target)

        changing.write_text("version-2-updated", encoding="utf-8")
        added = target / "added.md"
        added.write_text("extra", encoding="utf-8")
        report2 = service.run_scan(target)

        assert report1.session.id != report2.session.id
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        stable_rows = files_repo.find_by_path(stable)
        assert len(stable_rows) == 1
        assert len(records_repo.list_by_file(stable_rows[0].id)) == 2

        changing_rows = files_repo.find_by_path(changing)
        assert len(changing_rows) == 2
        assert {r.size_bytes for r in changing_rows} == {2, len("version-2-updated")}

        snap1 = {
            r.observed_name: r.observed_size_bytes
            for r in records_repo.list_by_session(report1.session.id)
        }
        snap2 = {
            r.observed_name: r.observed_size_bytes
            for r in records_repo.list_by_session(report2.session.id)
        }
        assert snap1 == {"stable.txt": 9, "changing.txt": 2}
        assert snap2 == {"stable.txt": 9, "changing.txt": 17, "added.md": 5}


def test_cancellation_during_scanning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling during FileScanner traversal persists discovered files and marks CANCELLED."""
    target = tmp_path / "scan_cancel"
    target.mkdir()
    for idx in range(6):
        (target / f"item_{idx}.txt").write_bytes(b"abc")

    token = CancellationToken()
    real_scandir = os.scandir

    class _CancellingScandir:
        def __init__(self, ctx: Any) -> None:
            self._ctx = ctx
            self._seen = 0

        def __enter__(self) -> _CancellingScandir:
            self._it = self._ctx.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self._ctx.__exit__(*args)

        def __iter__(self) -> _CancellingScandir:
            return self

        def __next__(self) -> Any:
            if self._seen >= 2:
                token.cancel()
            self._seen += 1
            return next(self._it)

    monkeypatch.setattr(os, "scandir", lambda path: _CancellingScandir(real_scandir(path)))

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(db, batch_size=2).run_scan(target, cancellation_token=token)

        assert report.status == "cancelled"
        assert report.cancelled is True
        assert report.cancelled_during_scan is True
        assert report.cancelled_during_persistence is False
        assert report.total_files == 2
        assert report.persisted_files == 2
        assert ScanFileRecordsRepository(db).count_by_session(report.session.id) == 2
        session = ScanSessionsRepository(db).get_by_id(report.session.id)
        assert session is not None
        assert session.status == "cancelled"
        assert session.total_files == 2


def test_cancellation_during_persistence_rolls_back_batches(tmp_path: Path) -> None:
    """Cancelling between persistence batches rolls back partial writes cleanly."""
    target = tmp_path / "persist_cancel"
    target.mkdir()
    for idx in range(7):
        (target / f"file_{idx}.txt").write_bytes(b"payload")

    token = CancellationToken()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        real_records_repo = ScanFileRecordsRepository(db)

        class _CancellingRecordsRepo:
            def create_batch(
                self,
                scan_session_id: int,
                observations: Sequence[tuple[int, FileEntry]],
                *,
                recorded_at: Any = None,
                conn: sqlite3.Connection | None = None,
            ) -> int:
                count = real_records_repo.create_batch(
                    scan_session_id,
                    observations,
                    recorded_at=recorded_at,
                    conn=conn,
                )
                # Cancel after batch 1 before batch 2 starts
                token.cancel()
                return count

        service = ScanService(
            db,
            records_repo=_CancellingRecordsRepo(),  # type: ignore[arg-type]
            batch_size=3,
        )
        report = service.run_scan(target, cancellation_token=token)

        assert report.status == "cancelled"
        assert report.cancelled is True
        assert report.cancelled_during_scan is False
        assert report.cancelled_during_persistence is True
        assert report.discovered_files == 7
        assert report.discovered_size_bytes == 7 * len(b"payload")
        assert report.persisted_files == 0
        assert report.persisted_size_bytes == 0
        assert report.total_files == 0
        assert report.total_size_bytes == 0
        assert report.batches_processed == 0
        assert real_records_repo.count_by_session(report.session.id) == 0

        # Batch 1 files must also have been rolled back
        files_repo = FilesRepository(db)
        for idx in range(7):
            assert files_repo.find_by_path(target / f"file_{idx}.txt") == []


def test_invalid_root_directory_raises_without_creating_session(tmp_path: Path) -> None:
    """Invalid root directories fail before creating any scan_sessions row."""
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("hi", encoding="utf-8")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        service = ScanService(db)
        sessions_repo = ScanSessionsRepository(db)

        with pytest.raises(ValueError, match="must not be empty"):
            service.run_scan("")
        with pytest.raises(ValueError, match="must not be empty"):
            service.run_scan("   ")
        with pytest.raises(FileNotFoundError):
            service.run_scan(tmp_path / "missing_dir")
        with pytest.raises(NotADirectoryError):
            service.run_scan(regular_file)

        assert sessions_repo.list_recent() == []


def test_database_write_failure_and_partial_batch_rollback(tmp_path: Path) -> None:
    """Failure on batch 2 of 3 rolls back batch 1 completely and marks session FAILED."""
    target = tmp_path / "batch_fail"
    target.mkdir()
    for idx in range(9):
        (target / f"f_{idx}.txt").write_bytes(b"data")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        real_records_repo = ScanFileRecordsRepository(db)

        class _FailSecondBatchRepo:
            def __init__(self) -> None:
                self.calls = 0

            def create_batch(
                self,
                scan_session_id: int,
                observations: Sequence[tuple[int, FileEntry]],
                *,
                recorded_at: Any = None,
                conn: sqlite3.Connection | None = None,
            ) -> int:
                self.calls += 1
                if self.calls == 2:
                    raise DatabaseError("simulated disk I/O error on batch 2")
                return real_records_repo.create_batch(
                    scan_session_id,
                    observations,
                    recorded_at=recorded_at,
                    conn=conn,
                )

        service = ScanService(
            db,
            records_repo=_FailSecondBatchRepo(),  # type: ignore[arg-type]
            batch_size=4,
        )

        with pytest.raises(DatabaseError, match="simulated disk I/O error"):
            service.run_scan(target)

        sessions = ScanSessionsRepository(db).list_recent()
        assert len(sessions) == 1
        assert sessions[0].status == "failed"
        assert sessions[0].total_files == 0
        assert sessions[0].error_message is not None
        assert "simulated disk I/O error" in sessions[0].error_message
        assert real_records_repo.count_by_session(sessions[0].id) == 0

        files_repo = FilesRepository(db)
        for idx in range(9):
            assert files_repo.find_by_path(target / f"f_{idx}.txt") == []


def test_session_is_running_during_scan_with_no_open_db_transaction(tmp_path: Path) -> None:
    """Session is RUNNING during filesystem scan and no SQLite transaction is held during I/O."""
    target = tmp_path / "running_check"
    target.mkdir()
    (target / "doc.txt").write_text("hello", encoding="utf-8")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sessions_repo = ScanSessionsRepository(db)
        observed_statuses: list[str] = []
        observed_in_tx: list[bool] = []
        real_scanner = FileScanner()

        class _InspectingScanner:
            def scan(
                self,
                root_path: str | Path,
                *,
                cancellation_token: CancellationToken | None = None,
            ) -> ScanResult:
                recent = sessions_repo.list_recent()
                observed_statuses.extend(s.status for s in recent)
                with db.read_connection() as conn:
                    observed_in_tx.append(conn.in_transaction)
                return real_scanner.scan(root_path, cancellation_token=cancellation_token)

        report = ScanService(
            db,
            scanner=_InspectingScanner(),  # type: ignore[arg-type]
        ).run_scan(target)

        assert observed_statuses == ["running"]
        assert observed_in_tx == [False]
        assert report.status == "completed"


def test_recovery_failure_preserves_original_exception_and_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """When both persistence and recovery fail, the original error is preserved and noted."""
    target = tmp_path / "double_fail"
    target.mkdir()
    (target / "a.txt").write_bytes(b"123")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        real_sessions = ScanSessionsRepository(db)

        class _FailingCompleteSessionsRepo:
            def create(self, *args: Any, **kwargs: Any) -> Any:
                return real_sessions.create(*args, **kwargs)

            def complete(self, *args: Any, **kwargs: Any) -> Any:
                if kwargs.get("status") == "failed":
                    raise DatabaseError("recovery database failure")
                return real_sessions.complete(*args, **kwargs)

        class _BrokenRecordsRepo:
            def create_batch(self, *args: Any, **kwargs: Any) -> int:
                raise RuntimeError("primary persistence crash")

        service = ScanService(
            db,
            sessions_repo=_FailingCompleteSessionsRepo(),  # type: ignore[arg-type]
            records_repo=_BrokenRecordsRepo(),  # type: ignore[arg-type]
        )

        with (
            caplog.at_level(logging.ERROR),
            pytest.raises(RuntimeError, match="primary persistence crash") as exc_info,
        ):
            service.run_scan(target)

        notes = getattr(exc_info.value, "__notes__", [])
        assert any(
            "Recovery failure" in note and "recovery database failure" in note for note in notes
        )
        assert "recovery database failure" in caplog.text


def test_scan_service_validation_and_closed_db(tmp_path: Path) -> None:
    """ScanService validates batch_size, dependencies, and closed DatabaseManager."""
    target = tmp_path / "val_dir"
    target.mkdir()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        with pytest.raises(ValueError, match="batch_size"):
            ScanService(db, batch_size=0)
        with pytest.raises(ValueError, match="batch_size"):
            ScanService(db, batch_size=-3)
        with pytest.raises(ValueError, match="batch_size"):
            ScanService(db, batch_size=True)
        with pytest.raises(TypeError):
            ScanService(None)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="scanner"):
            ScanService(db, scanner=object())  # type: ignore[arg-type]

    # db is now closed after exiting the context manager
    service = ScanService(db)
    with pytest.raises(DatabaseClosedError):
        service.run_scan(target)


def test_no_modification_of_original_files(tmp_path: Path) -> None:
    """End-to-end scan and persistence never modifies user files."""
    target = tmp_path / "immutable"
    target.mkdir()
    file_a = target / "one.txt"
    file_b = target / "two.bin"
    file_a.write_text("keep intact", encoding="utf-8")
    file_b.write_bytes(b"\x01\x02\x03\x04")

    before = {p: (p.stat().st_size, p.stat().st_mtime_ns, _sha256(p)) for p in (file_a, file_b)}

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(db).run_scan(target)
        assert report.persisted_files == 2

    for p, expected in before.items():
        assert (p.stat().st_size, p.stat().st_mtime_ns, _sha256(p)) == expected


def test_large_directory_with_batched_persistence(tmp_path: Path) -> None:
    """Large directory persists accurately across multiple batches in one atomic write."""
    target = tmp_path / "large_tree"
    subdirs = [target / f"bucket_{i}" for i in range(5)]
    for d in subdirs:
        d.mkdir(parents=True)

    total_expected = 1250
    for idx in range(total_expected):
        folder = subdirs[idx % len(subdirs)]
        (folder / f"file_{idx:04d}.txt").write_bytes(b"x")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(db, batch_size=200).run_scan(target)

        assert report.status == "completed"
        assert report.total_files == total_expected
        assert report.persisted_files == total_expected
        assert report.total_folders == 5
        assert report.total_size_bytes == total_expected
        assert report.batches_processed == 7
        assert ScanFileRecordsRepository(db).count_by_session(report.session.id) == total_expected


def test_cancellation_on_zero_file_scan_after_scan_completes(tmp_path: Path) -> None:
    """Cancelling right after an empty scan finishes still marks session CANCELLED."""
    empty_dir = tmp_path / "empty_after_scan"
    empty_dir.mkdir()
    token = CancellationToken()
    real_scanner = FileScanner()

    class _PostScanCancellingScanner:
        def scan(
            self,
            root_path: str | Path,
            *,
            cancellation_token: CancellationToken | None = None,
        ) -> ScanResult:
            res = real_scanner.scan(root_path, cancellation_token=cancellation_token)
            assert res.cancelled is False
            token.cancel()
            return res

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(
            db,
            scanner=_PostScanCancellingScanner(),  # type: ignore[arg-type]
        ).run_scan(empty_dir, cancellation_token=token)

        assert report.status == "cancelled"
        assert report.cancelled is True
        assert report.cancelled_during_scan is False
        assert report.cancelled_during_persistence is True
        assert report.discovered_files == 0
        assert report.persisted_files == 0

        session = ScanSessionsRepository(db).get_by_id(report.session.id)
        assert session is not None
        assert session.status == "cancelled"


def test_cancellation_during_final_batch_rechecked_before_commit(tmp_path: Path) -> None:
    """Cancellation triggered during the final batch rolls back the entire transaction."""
    target = tmp_path / "single_final_batch"
    target.mkdir()
    for idx in range(4):
        (target / f"item_{idx}.txt").write_bytes(b"12345")

    token = CancellationToken()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        real_records = ScanFileRecordsRepository(db)

        class _CancelDuringFinalBatchRepo:
            def create_batch(
                self,
                scan_session_id: int,
                observations: Sequence[tuple[int, FileEntry]],
                *,
                recorded_at: Any = None,
                conn: sqlite3.Connection | None = None,
            ) -> int:
                inserted = real_records.create_batch(
                    scan_session_id,
                    observations,
                    recorded_at=recorded_at,
                    conn=conn,
                )
                # Trigger cancellation during the final/only batch before commit
                token.cancel()
                return inserted

        report = ScanService(
            db,
            records_repo=_CancelDuringFinalBatchRepo(),  # type: ignore[arg-type]
            batch_size=4,
        ).run_scan(target, cancellation_token=token)

        assert report.status == "cancelled"
        assert report.cancelled_during_scan is False
        assert report.cancelled_during_persistence is True
        assert report.discovered_files == 4
        assert report.discovered_size_bytes == 20
        assert report.persisted_files == 0
        assert report.persisted_size_bytes == 0
        assert real_records.count_by_session(report.session.id) == 0

        files_repo = FilesRepository(db)
        for idx in range(4):
            assert files_repo.find_by_path(target / f"item_{idx}.txt") == []


def test_inconsistent_scanner_result_fails_and_rolls_back(tmp_path: Path) -> None:
    """Scanner returning mismatched total_files vs len(files) fails and marks session FAILED."""
    target = tmp_path / "inconsistent"
    target.mkdir()
    (target / "only.txt").write_bytes(b"abc")
    real_scanner = FileScanner()

    class _MismatchedScanner:
        def scan(
            self,
            root_path: str | Path,
            *,
            cancellation_token: CancellationToken | None = None,
        ) -> ScanResult:
            res = real_scanner.scan(root_path, cancellation_token=cancellation_token)
            res.total_files = 99
            return res

    with DatabaseManager(tmp_path / "ssg.db") as db:
        service = ScanService(
            db,
            scanner=_MismatchedScanner(),  # type: ignore[arg-type]
        )
        with pytest.raises(ValueError, match="Inconsistent ScanResult"):
            service.run_scan(target)

        sessions = ScanSessionsRepository(db).list_recent()
        assert len(sessions) == 1
        assert sessions[0].status == "failed"
        assert ScanFileRecordsRepository(db).count_by_session(sessions[0].id) == 0


def test_recovery_failure_with_closed_db_and_cancel_recovery_logging(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """DatabaseClosedError during recovery preserves primary error and notes RUNNING risk."""
    target = tmp_path / "closed_recovery"
    target.mkdir()
    (target / "a.txt").write_bytes(b"123")

    # 1. Closed DB during failure recovery
    db_file = tmp_path / "ssg1.db"
    with DatabaseManager(db_file) as db:
        real_scanner = FileScanner()

        class _ClosingScanner:
            def scan(
                self,
                root_path: str | Path,
                *,
                cancellation_token: CancellationToken | None = None,
            ) -> ScanResult:
                res = real_scanner.scan(root_path, cancellation_token=cancellation_token)
                db.close()
                return res

        with (
            caplog.at_level(logging.ERROR),
            pytest.raises(DatabaseClosedError) as exc_info,
        ):
            ScanService(
                db,
                scanner=_ClosingScanner(),  # type: ignore[arg-type]
            ).run_scan(target)

        notes = getattr(exc_info.value, "__notes__", [])
        assert any("DatabaseManager is closed" in note and "'running'" in note for note in notes)
        assert "DatabaseManager is closed" in caplog.text

    # Reopen and confirm session stayed 'running' with 0 records (honest state, not claimed failed)
    with DatabaseManager(db_file) as reopened:
        sessions = ScanSessionsRepository(reopened).list_recent()
        assert len(sessions) == 1
        assert sessions[0].status == "running"
        assert ScanFileRecordsRepository(reopened).count_by_session(sessions[0].id) == 0

    # 2. Failure while marking persistence-cancelled session as 'cancelled' logs and re-raises
    caplog.clear()
    db_file_2 = tmp_path / "ssg2.db"
    with DatabaseManager(db_file_2) as db2:
        real_sessions = ScanSessionsRepository(db2)
        token = CancellationToken()

        class _FailCancelCompleteSessions:
            def create(self, *args: Any, **kwargs: Any) -> Any:
                return real_sessions.create(*args, **kwargs)

            def complete(self, *args: Any, **kwargs: Any) -> Any:
                if kwargs.get("status") == "cancelled":
                    raise DatabaseError("cannot update cancelled status")
                return real_sessions.complete(*args, **kwargs)

        class _CancelBeforePersistScanner:
            def scan(
                self,
                root_path: str | Path,
                *,
                cancellation_token: CancellationToken | None = None,
            ) -> ScanResult:
                res = FileScanner().scan(root_path, cancellation_token=cancellation_token)
                token.cancel()
                return res

        with (
            caplog.at_level(logging.ERROR),
            pytest.raises(DatabaseError, match="cannot update cancelled status") as cancel_exc,
        ):
            ScanService(
                db2,
                scanner=_CancelBeforePersistScanner(),  # type: ignore[arg-type]
                sessions_repo=_FailCancelCompleteSessions(),  # type: ignore[arg-type]
            ).run_scan(target, cancellation_token=token)

        cancel_notes = getattr(cancel_exc.value, "__notes__", [])
        assert any("rolled back after cancellation" in n and "'running'" in n for n in cancel_notes)
        assert "failed to finalize session as 'cancelled'" in caplog.text


def test_concurrent_run_scan_on_same_scan_service_instance(tmp_path: Path) -> None:
    """Concurrent run_scan() calls on one ScanService isolate sessions, records, and reports."""
    dir_alpha = tmp_path / "alpha"
    dir_beta = tmp_path / "beta"
    dir_alpha.mkdir()
    dir_beta.mkdir()

    for idx in range(40):
        (dir_alpha / f"a_{idx:02d}.txt").write_bytes(b"aa")
    for idx in range(60):
        (dir_beta / f"b_{idx:02d}.log").write_bytes(b"bbb")

    with DatabaseManager(tmp_path / "concurrent.db") as db:
        service = ScanService(db, batch_size=15)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_a = pool.submit(service.run_scan, dir_alpha)
            fut_b = pool.submit(service.run_scan, dir_beta)
            report_a = fut_a.result()
            report_b = fut_b.result()

        assert report_a.session.id != report_b.session.id
        assert report_a.root_path == dir_alpha.resolve()
        assert report_b.root_path == dir_beta.resolve()
        assert report_a.persisted_files == 40
        assert report_b.persisted_files == 60
        assert report_a.batches_processed == 3
        assert report_b.batches_processed == 4

        records_repo = ScanFileRecordsRepository(db)
        recs_a = records_repo.list_by_session(report_a.session.id)
        recs_b = records_repo.list_by_session(report_b.session.id)
        assert len(recs_a) == 40
        assert len(recs_b) == 60
        assert all(r.observed_path.is_relative_to(dir_alpha.resolve()) for r in recs_a)
        assert all(r.observed_path.is_relative_to(dir_beta.resolve()) for r in recs_b)


def test_error_message_formatting_empty_and_bounded(tmp_path: Path) -> None:
    """Empty exception messages format cleanly and oversized error messages are bounded."""
    target = tmp_path / "err_fmt"
    target.mkdir()
    (target / "f.txt").write_bytes(b"1")

    with DatabaseManager(tmp_path / "ssg.db") as db:

        class _EmptyMsgRepo:
            def create_batch(self, *args: Any, **kwargs: Any) -> int:
                raise RuntimeError

        with pytest.raises(RuntimeError):
            ScanService(
                db,
                records_repo=_EmptyMsgRepo(),  # type: ignore[arg-type]
            ).run_scan(target)

        class _LongMsgRepo:
            def create_batch(self, *args: Any, **kwargs: Any) -> int:
                raise ValueError("Z" * 1200)

        with pytest.raises(ValueError):
            ScanService(
                db,
                records_repo=_LongMsgRepo(),  # type: ignore[arg-type]
            ).run_scan(target)

        sessions = ScanSessionsRepository(db).list_recent()
        assert len(sessions) == 2
        by_err = [s.error_message for s in sessions]
        # Newest first: LongMsgRepo, then EmptyMsgRepo
        assert by_err[0] is not None
        assert len(by_err[0]) == 500
        assert by_err[0].endswith("...")
        assert by_err[0].startswith("ValueError: ZZZ")
        assert by_err[1] == "RuntimeError"
