"""Tests for Phase 2 SQLite database foundation, migrations, and repositories."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ssg_engine.core.models import FileEntry
from ssg_engine.db import (
    MIGRATIONS,
    DatabaseClosedError,
    DatabaseError,
    DatabaseManager,
    FilesRepository,
    IntegrityConstraintError,
    Migration,
    MigrationError,
    MigrationRunner,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
    get_default_database_path,
    resolve_database_path,
)
from ssg_engine.scanner.file_scanner import scan_directory


def test_default_database_path_not_inside_package_source() -> None:
    """Default database path lives in user local app data, never inside ssg_engine."""
    default_path = get_default_database_path()
    package_root = Path(__file__).resolve().parent.parent / "ssg_engine"
    assert not default_path.is_relative_to(package_root)
    assert default_path.name == "ssg.db"


def test_resolve_database_path_rejects_invalid_and_package_paths(tmp_path: Path) -> None:
    """Path resolution rejects empty strings, directories, and package source locations."""
    with pytest.raises(ValueError, match="must not be empty"):
        resolve_database_path("")
    with pytest.raises(ValueError, match="must not be empty"):
        resolve_database_path("   ")
    with pytest.raises(ValueError, match="not a directory"):
        resolve_database_path(tmp_path)

    package_db = Path(__file__).resolve().parent.parent / "ssg_engine" / "bad.db"
    with pytest.raises(ValueError, match="package source"):
        resolve_database_path(package_db)


def test_database_creation_wal_and_idempotent_migrations(tmp_path: Path) -> None:
    """DatabaseManager creates DB, configures WAL once, and applies migrations idempotently."""
    db_file = tmp_path / "nested" / "test_ssg.db"

    with DatabaseManager(db_file) as db:
        assert db_file.exists()
        assert db.is_initialized is True
        assert db.get_schema_version() == 1

        applied = db.get_applied_migrations()
        assert [m.version for m in applied] == [1]
        assert applied[0].name == "initial_schema"

        with db.read_connection() as conn:
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }

        assert str(journal_mode).lower() == "wal"
        assert fk_enabled == 1
        assert user_version == 1
        assert {"schema_migrations", "scan_sessions", "files", "scan_file_records"} <= tables

        # Repeated initialization must be a no-op
        second_run = db.initialize()
        assert second_run == []
        assert db.get_schema_version() == 1


def test_failed_migration_rolls_back_atomically(tmp_path: Path) -> None:
    """A failing migration rolls back schema DDL, schema_migrations row, and user_version."""
    db_file = tmp_path / "rollback_migration.db"
    bad_migration = Migration(
        version=2,
        name="broken_v2",
        statements=(
            "CREATE TABLE partial_table (id INTEGER PRIMARY KEY)",
            "INSERT INTO non_existent_table (x) VALUES (1)",
        ),
    )

    db = DatabaseManager(db_file, migrations=(*MIGRATIONS, bad_migration))
    with pytest.raises(MigrationError, match="broken_v2"):
        db.initialize()

    # Migration v1 committed before v2 failed; v2's CREATE TABLE, row, and user_version rolled back.
    assert db.get_schema_version() == 1
    assert [m.version for m in db.get_applied_migrations()] == [1]

    with db.read_connection() as conn:
        partial_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'partial_table'"
        ).fetchone()
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]

    assert partial_table is None
    assert user_version == 1
    db.close()


def test_close_releases_resources_and_raises_database_closed_error(tmp_path: Path) -> None:
    """Operations after close() raise DatabaseClosedError cleanly, and close() is idempotent."""
    db_file = tmp_path / "lifecycle.db"
    db = DatabaseManager(db_file)
    db.initialize()
    assert db.is_closed is False

    db.close()
    assert db.is_closed is True
    db.close()  # Idempotent

    with pytest.raises(DatabaseClosedError):
        db.initialize()
    with pytest.raises(DatabaseClosedError):
        db.get_schema_version()
    with pytest.raises(DatabaseClosedError), db.read_connection():
        pass
    with pytest.raises(DatabaseClosedError), db.write_transaction():
        pass


def _make_entry(
    path: Path,
    *,
    size_bytes: int = 128,
    modified_at: datetime | None = None,
) -> FileEntry:
    ts = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    return FileEntry(
        name=path.name,
        path=path,
        extension=path.suffix.lower(),
        size_bytes=size_bytes,
        created_at=ts,
        modified_at=modified_at,
        accessed_at=ts,
    )


def test_insert_and_retrieve_scan_sessions(tmp_path: Path) -> None:
    """ScanSessionsRepository creates, completes, and queries scan sessions."""
    db_file = tmp_path / "sessions.db"
    with DatabaseManager(db_file) as db:
        repo = ScanSessionsRepository(db)
        assert repo.get_by_id(999) is None

        s1 = repo.create(tmp_path / "dir_a", started_at=datetime(2026, 12, 14, 9, 0, tzinfo=UTC))
        assert s1.id > 0
        assert s1.status == "running"
        assert s1.completed_at is None

        completed_s1 = repo.complete(
            s1.id,
            status="completed",
            total_files=10,
            total_folders=2,
            total_size_bytes=2048,
            skipped_symlinks=1,
            error_count=0,
            duration_seconds=0.125,
        )
        assert completed_s1.status == "completed"
        assert completed_s1.completed_at is not None
        assert completed_s1.total_files == 10
        assert completed_s1.total_size_bytes == 2048
        assert completed_s1.skipped_symlinks == 1

        s2 = repo.create(
            tmp_path / "dir_b",
            status="cancelled",
            started_at=datetime(2026, 12, 14, 10, 0, tzinfo=UTC),
        )
        fetched = repo.get_by_id(s1.id)
        assert fetched == completed_s1

        recent = repo.list_recent(limit=10)
        assert [s.id for s in recent] == [s2.id, s1.id]

        with pytest.raises(DatabaseError, match="not found"):
            repo.complete(999999)


def test_insert_and_retrieve_files_and_scan_records(tmp_path: Path) -> None:
    """FilesRepository and ScanFileRecordsRepository persist and link observations."""
    db_file = tmp_path / "files_and_records.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        session = sessions_repo.create(tmp_path)
        sample_path = (tmp_path / "report.txt").resolve()
        entry = _make_entry(sample_path, size_bytes=512, modified_at=None)

        file_rec = files_repo.create(entry)
        assert file_rec.id > 0
        assert file_rec.name == "report.txt"
        assert file_rec.path == sample_path
        assert file_rec.modified_at is None

        assert files_repo.get_by_id(file_rec.id) == file_rec
        assert files_repo.find_by_path(sample_path) == [file_rec]

        obs = records_repo.create(session.id, file_rec.id, entry)
        assert obs.scan_session_id == session.id
        assert obs.file_id == file_rec.id
        assert obs.observed_size_bytes == 512
        assert obs.observed_modified_at is None

        assert records_repo.count_by_session(session.id) == 1
        assert records_repo.list_by_session(session.id) == [obs]
        assert records_repo.list_by_file(file_rec.id) == [obs]


def test_foreign_key_constraints_and_cascade_delete(tmp_path: Path) -> None:
    """Foreign key enforcement rejects orphan scan_file_records and cascades deletes."""
    db_file = tmp_path / "fk.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        session = sessions_repo.create(tmp_path)
        file_rec = files_repo.create(_make_entry(tmp_path / "item.bin"))

        # Nonexistent scan_session_id
        with pytest.raises(IntegrityConstraintError):
            records_repo.create(99999, file_rec.id, _make_entry(tmp_path / "item.bin"))

        # Nonexistent file_id
        with pytest.raises(IntegrityConstraintError):
            records_repo.create(session.id, 99999, _make_entry(tmp_path / "item.bin"))

        # Valid link then delete parent scan_session -> cascades child scan_file_records
        records_repo.create(session.id, file_rec.id, _make_entry(tmp_path / "item.bin"))
        assert records_repo.count_by_session(session.id) == 1

        with db.write_transaction() as conn:
            conn.execute("DELETE FROM scan_sessions WHERE id = ?", (session.id,))

        assert records_repo.count_by_session(session.id) == 0


def test_write_transaction_rollback_leaves_no_partial_state(tmp_path: Path) -> None:
    """An exception mid-transaction rolls back all inserts in that transaction."""
    db_file = tmp_path / "rollback.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)

        with pytest.raises(RuntimeError, match="abort batch"), db.write_transaction() as conn:
            sessions_repo.create(tmp_path, conn=conn)
            files_repo.create(_make_entry(tmp_path / "ghost.txt"), conn=conn)
            raise RuntimeError("abort batch")

        assert sessions_repo.list_recent() == []
        assert files_repo.find_by_path(tmp_path / "ghost.txt") == []


def test_batch_insertion_and_pagination(tmp_path: Path) -> None:
    """Batch insertion writes many files and scan_file_records in one transaction."""
    db_file = tmp_path / "batch.db"
    mod_time = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)
    entries = [
        _make_entry(tmp_path / f"file_{i:03d}.log", size_bytes=i * 10, modified_at=mod_time)
        for i in range(150)
    ]

    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        with db.write_transaction() as conn:
            session = sessions_repo.create(tmp_path, conn=conn)
            file_rows = files_repo.create_batch(entries, conn=conn)
            inserted = records_repo.create_batch(
                session.id,
                list(zip((f.id for f in file_rows), entries, strict=True)),
                conn=conn,
            )
            sessions_repo.complete(
                session.id,
                total_files=len(entries),
                total_size_bytes=sum(e.size_bytes for e in entries),
                conn=conn,
            )

        assert inserted == 150
        assert records_repo.count_by_session(session.id) == 150

        page = records_repo.list_by_session(session.id, limit=10, offset=20)
        assert len(page) == 10
        assert page[0].observed_name == "file_020.log"
        assert page[9].observed_name == "file_029.log"


def test_repeated_scans_provisional_identity_and_reopen_persistence(tmp_path: Path) -> None:
    """Repeated scans preserve per-scan snapshots and persist cleanly across DB reopen."""
    scan_dir = tmp_path / "workspace"
    scan_dir.mkdir()
    unchanged = scan_dir / "stable.txt"
    mutable = scan_dir / "changing.txt"
    unchanged.write_text("same content", encoding="utf-8")
    mutable.write_text("v1", encoding="utf-8")

    db_file = tmp_path / "db" / "ssg.db"

    # Scan 1
    scan1_res = scan_directory(scan_dir)
    t1 = datetime(2026, 12, 14, 11, 0, 0, tzinfo=UTC)
    with DatabaseManager(db_file) as db1:
        sessions_repo = ScanSessionsRepository(db1)
        files_repo = FilesRepository(db1)
        records_repo = ScanFileRecordsRepository(db1)

        with db1.write_transaction() as conn:
            s1 = sessions_repo.create(scan_dir, started_at=t1, conn=conn)
            f1 = files_repo.resolve_or_create_provisional_batch(
                scan1_res.files, seen_at=t1, conn=conn
            )
            records_repo.create_batch(
                s1.id,
                list(zip((f.id for f in f1), scan1_res.files, strict=True)),
                recorded_at=t1,
                conn=conn,
            )
            sessions_repo.complete(
                s1.id,
                total_files=scan1_res.total_files,
                total_size_bytes=scan1_res.total_size_bytes,
                conn=conn,
            )
        s1_id = s1.id

    # Modify one file and add a new file before Scan 2
    mutable.write_text("version-two-longer", encoding="utf-8")
    added = scan_dir / "added.md"
    added.write_text("new", encoding="utf-8")

    scan2_res = scan_directory(scan_dir)
    t2 = t1 + timedelta(minutes=5)

    # Reopen DB and run Scan 2
    with DatabaseManager(db_file) as db2:
        sessions_repo = ScanSessionsRepository(db2)
        files_repo = FilesRepository(db2)
        records_repo = ScanFileRecordsRepository(db2)

        with db2.write_transaction() as conn:
            s2 = sessions_repo.create(scan_dir, started_at=t2, conn=conn)
            f2 = files_repo.resolve_or_create_provisional_batch(
                scan2_res.files, seen_at=t2, conn=conn
            )
            records_repo.create_batch(
                s2.id,
                list(zip((f.id for f in f2), scan2_res.files, strict=True)),
                recorded_at=t2,
                conn=conn,
            )
            sessions_repo.complete(
                s2.id,
                total_files=scan2_res.total_files,
                total_size_bytes=scan2_res.total_size_bytes,
                conn=conn,
            )
        s2_id = s2.id

    # Reopen again and verify full persisted history
    with DatabaseManager(db_file) as db3:
        sessions_repo = ScanSessionsRepository(db3)
        files_repo = FilesRepository(db3)
        records_repo = ScanFileRecordsRepository(db3)

        recent = sessions_repo.list_recent()
        assert [s.id for s in recent] == [s2_id, s1_id]
        assert recent[1].total_files == 2
        assert recent[0].total_files == 3

        # Unchanged file provisionally reused its file_id across both scans
        stable_records = files_repo.find_by_path(unchanged.resolve())
        assert len(stable_records) == 1
        assert stable_records[0].first_seen_at == t1
        assert stable_records[0].last_seen_at == t2
        stable_history = records_repo.list_by_file(stable_records[0].id)
        assert len(stable_history) == 2

        # Modified file created a new files row rather than overwriting prior size snapshot
        mutable_records = files_repo.find_by_path(mutable.resolve())
        assert len(mutable_records) == 2
        assert {r.size_bytes for r in mutable_records} == {2, len("version-two-longer")}

        s1_obs = records_repo.list_by_session(s1_id)
        s2_obs = records_repo.list_by_session(s2_id)
        assert len(s1_obs) == 2
        assert len(s2_obs) == 3
        assert {o.observed_name: o.observed_size_bytes for o in s1_obs}["changing.txt"] == 2
        assert {o.observed_name: o.observed_size_bytes for o in s2_obs}["changing.txt"] == len(
            "version-two-longer"
        )


def test_single_writer_serialization_across_threads(tmp_path: Path) -> None:
    """Concurrent writes via DatabaseManager serialize cleanly without locking errors."""
    db_file = tmp_path / "concurrent.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)

        def create_session(idx: int) -> int:
            rec = sessions_repo.create(tmp_path / f"dir_{idx}")
            return rec.id

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(create_session, range(20)))

        assert len(set(ids)) == 20
        assert len(sessions_repo.list_recent(limit=50)) == 20


def test_nested_write_transactions_savepoints(tmp_path: Path) -> None:
    """Nested write_transaction() calls use SAVEPOINTs safely for commit and rollback."""
    db_file = tmp_path / "savepoints.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)

        # 1. Inner succeeds + outer succeeds
        with db.write_transaction() as outer_conn:
            sessions_repo.create(tmp_path / "outer_ok", conn=outer_conn)
            with db.write_transaction() as inner_conn:
                files_repo.create(_make_entry(tmp_path / "inner_ok.txt"), conn=inner_conn)

        assert len(sessions_repo.list_recent()) == 1
        assert len(files_repo.find_by_path(tmp_path / "inner_ok.txt")) == 1

        # 2. Inner fails and is caught inside outer -> inner rolls back, outer still commits
        with db.write_transaction() as outer_conn:
            sessions_repo.create(tmp_path / "outer_survives", conn=outer_conn)
            with pytest.raises(RuntimeError, match="inner failure"), db.write_transaction():
                files_repo.create(_make_entry(tmp_path / "inner_rolled_back.txt"))
                raise RuntimeError("inner failure")

        assert len(sessions_repo.list_recent()) == 2
        assert files_repo.find_by_path(tmp_path / "inner_rolled_back.txt") == []

        # 3. Inner succeeds, then outer fails -> both roll back
        with (
            pytest.raises(RuntimeError, match="outer failure"),
            db.write_transaction() as outer_conn,
        ):
            sessions_repo.create(tmp_path / "outer_aborted", conn=outer_conn)
            with db.write_transaction() as inner_conn:
                files_repo.create(_make_entry(tmp_path / "inner_also_aborted.txt"), conn=inner_conn)
            raise RuntimeError("outer failure")

        assert len(sessions_repo.list_recent()) == 2
        assert files_repo.find_by_path(tmp_path / "inner_also_aborted.txt") == []

        # 4. Starting write_transaction inside read_connection raises DatabaseError
        with (
            db.read_connection(),
            pytest.raises(DatabaseError, match="read_connection"),
            db.write_transaction(),
        ):
            pass


def test_read_connection_is_read_only_and_rejects_external_non_tx_writes(tmp_path: Path) -> None:
    """read_connection blocks writes and repositories reject non-transactional connections."""
    db_file = tmp_path / "readonly.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        # Direct SQL write inside read_connection must fail via PRAGMA query_only = ON
        with (
            pytest.raises(DatabaseError, match="readonly"),
            db.read_connection() as rconn,
        ):
            rconn.execute(
                "INSERT INTO scan_sessions (root_path, status, started_at) VALUES (?, ?, ?)",
                (str(tmp_path), "running", "2026-12-14T10:00:00+00:00"),
            )

        # Passing a non-transactional connection to repository write methods must fail
        with db.read_connection() as rconn:
            with pytest.raises(DatabaseError, match="active write transaction"):
                sessions_repo.create(tmp_path, conn=rconn)
            with pytest.raises(DatabaseError, match="active write transaction"):
                files_repo.create(_make_entry(tmp_path / "no_tx.txt"), conn=rconn)
            with pytest.raises(DatabaseError, match="active write transaction"):
                records_repo.create(1, 1, _make_entry(tmp_path / "no_tx.txt"), conn=rconn)

        assert sessions_repo.list_recent() == []


def test_non_sqlite_migration_failure_rolls_back_without_dangling_transaction(
    tmp_path: Path,
) -> None:
    """Unexpected non-SQLite exceptions during migration roll back cleanly with no open txn."""
    db_file = tmp_path / "non_sqlite_mig_fail.db"
    with DatabaseManager(db_file) as db:
        assert db.get_schema_version() == 1

    # Open raw connection and simulate an unexpected RuntimeError mid-migration v2
    raw_conn = sqlite3.connect(db_file, isolation_level=None)
    raw_conn.row_factory = sqlite3.Row

    class _ExplodingConnProxy:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        @property
        def in_transaction(self) -> bool:
            return self._inner.in_transaction

        def execute(self, sql: str, params: tuple[object, ...] = ()) -> sqlite3.Cursor:
            if "INSERT INTO schema_migrations" in sql:
                raise RuntimeError("unexpected crash during migration")
            return self._inner.execute(sql, params)

    v2 = Migration(
        version=2,
        name="v2_interrupted",
        statements=("CREATE TABLE interrupted_tbl (id INTEGER PRIMARY KEY)",),
    )

    try:
        with pytest.raises(RuntimeError, match="unexpected crash"):
            MigrationRunner._apply_single(_ExplodingConnProxy(raw_conn), v2)  # type: ignore[arg-type]

        assert raw_conn.in_transaction is False
        table_row = raw_conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'interrupted_tbl'"
        ).fetchone()
        assert table_row is None
        assert raw_conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert [r[0] for r in raw_conn.execute("SELECT version FROM schema_migrations")] == [1]
    finally:
        raw_conn.close()


def test_migration_version_mismatch_and_unsupported_newer_version(tmp_path: Path) -> None:
    """Mismatched PRAGMA user_version and newer unknown schema versions raise MigrationError."""
    mismatch_db = tmp_path / "mismatch.db"
    with DatabaseManager(mismatch_db) as db:
        with db.write_transaction() as conn:
            conn.execute("PRAGMA user_version = 42")

        with pytest.raises(MigrationError, match="Schema version mismatch"):
            db.get_schema_version()
        with pytest.raises(MigrationError, match="Schema version mismatch"):
            db.initialize()

    newer_db = tmp_path / "newer.db"
    with DatabaseManager(newer_db) as db:
        with db.write_transaction() as conn:
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (99, "future_schema", "2026-12-14T12:00:00+00:00"),
            )
            conn.execute("PRAGMA user_version = 99")

        with pytest.raises(MigrationError, match="Unsupported database schema version 99"):
            db.get_schema_version()
        with pytest.raises(MigrationError, match="Unsupported database schema version 99"):
            db.initialize()


def test_path_validation_busy_timeout_and_unwritable_parent(tmp_path: Path) -> None:
    """Rejects :memory: paths, invalid busy_timeout_ms, and wraps open OSError cleanly."""
    for mem_path in (":memory:", "  :MEMORY: ", "file::memory:?cache=shared"):
        with pytest.raises(ValueError, match="In-memory"):
            resolve_database_path(mem_path)

    valid_db = tmp_path / "valid.db"
    with pytest.raises(ValueError, match="busy_timeout_ms"):
        DatabaseManager(valid_db, busy_timeout_ms=-1)
    with pytest.raises(ValueError, match="busy_timeout_ms"):
        DatabaseManager(valid_db, busy_timeout_ms=True)

    # Parent path is an existing file -> mkdir raises OSError, wrapped as DatabaseError
    blocking_file = tmp_path / "not_a_dir"
    blocking_file.write_text("x", encoding="utf-8")
    blocked_db = DatabaseManager(blocking_file / "ssg.db")
    with pytest.raises(DatabaseError, match="Failed to open SQLite database"):
        blocked_db.initialize()


def test_windows_path_normalization_and_session_state_transitions(tmp_path: Path) -> None:
    """Paths normalize consistently across drive casing and sessions enforce valid transitions."""
    db_file = tmp_path / "norm.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)

        with pytest.raises(ValueError, match="must not be empty"):
            sessions_repo.create("")
        with pytest.raises(ValueError, match="must not be empty"):
            sessions_repo.create("   ")

        target_file = (tmp_path / "sub" / "sample.txt").resolve()
        files_repo.create(_make_entry(target_file))

        # Query with lowercase drive letter and forward slashes
        raw_str = str(target_file)
        if len(raw_str) >= 2 and raw_str[1] == ":":
            lowercase_drive_path = raw_str[0].lower() + raw_str[1:].replace("\\", "/")
            assert len(files_repo.find_by_path(lowercase_drive_path)) == 1

        session = sessions_repo.create(tmp_path)
        with pytest.raises(ValueError, match="Completion status"):
            sessions_repo.complete(session.id, status="running")
        with pytest.raises(ValueError, match="total_files"):
            sessions_repo.complete(session.id, total_files=-1)

        completed = sessions_repo.complete(session.id, status="completed")
        assert completed.status == "completed"

        with pytest.raises(DatabaseError, match="cannot transition"):
            sessions_repo.complete(session.id, status="failed")


def test_mid_batch_constraint_failure_rolls_back_entire_batch(tmp_path: Path) -> None:
    """Constraint failure mid-batch rolls back every row in the batch atomically."""
    db_file = tmp_path / "batch_rollback.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        # 1. Mid-batch CHECK constraint failure in FilesRepository.create_batch
        bad_entries = [
            _make_entry(tmp_path / f"f_{i}.txt", size_bytes=(-1 if i == 5 else 100))
            for i in range(10)
        ]
        with pytest.raises(IntegrityConstraintError):
            files_repo.create_batch(bad_entries)

        for i in range(10):
            assert files_repo.find_by_path(tmp_path / f"f_{i}.txt") == []

        # 2. Mid-batch FK constraint failure in ScanFileRecordsRepository.create_batch
        session = sessions_repo.create(tmp_path)
        good_entries = [_make_entry(tmp_path / f"g_{i}.txt") for i in range(6)]
        good_files = files_repo.create_batch(good_entries)
        observations = [(999999 if i == 3 else good_files[i].id, good_entries[i]) for i in range(6)]
        with pytest.raises(IntegrityConstraintError):
            records_repo.create_batch(session.id, observations)

        assert records_repo.count_by_session(session.id) == 0


def test_deleting_file_cascades_to_scan_file_records(tmp_path: Path) -> None:
    """Deleting a parent files row cascades and removes linked scan_file_records."""
    db_file = tmp_path / "file_cascade.db"
    with DatabaseManager(db_file) as db:
        sessions_repo = ScanSessionsRepository(db)
        files_repo = FilesRepository(db)
        records_repo = ScanFileRecordsRepository(db)

        session = sessions_repo.create(tmp_path)
        entry = _make_entry(tmp_path / "cascade_target.txt")
        file_rec = files_repo.create(entry)
        records_repo.create(session.id, file_rec.id, entry)
        assert len(records_repo.list_by_file(file_rec.id)) == 1

        with db.write_transaction() as conn:
            conn.execute("DELETE FROM files WHERE id = ?", (file_rec.id,))

        assert files_repo.get_by_id(file_rec.id) is None
        assert records_repo.list_by_file(file_rec.id) == []
        assert records_repo.count_by_session(session.id) == 0
