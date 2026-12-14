"""Unit and integration tests for Phase 4 Storage Analytics Engine."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ssg_engine import FileEntry, ScanService
from ssg_engine.analytics import (
    STORAGE_CATEGORIES,
    AmbiguousPathError,
    CategoryMapper,
    SessionNotFoundError,
    StorageAnalyticsEngine,
)
from ssg_engine.analytics import queries as analytics_queries
from ssg_engine.db import (
    DatabaseClosedError,
    DatabaseError,
    DatabaseManager,
    FilesRepository,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
)


def _persist_synthetic_session(
    db: DatabaseManager,
    root_path: Path,
    entries: list[FileEntry],
) -> int:
    sessions_repo = ScanSessionsRepository(db)
    files_repo = FilesRepository(db)
    records_repo = ScanFileRecordsRepository(db)

    with db.write_transaction() as conn:
        session = sessions_repo.create(root_path, conn=conn)
        file_records = files_repo.create_batch(entries, conn=conn)
        records_repo.create_batch(
            session.id,
            list(zip((f.id for f in file_records), entries, strict=True)),
            conn=conn,
        )
        sessions_repo.complete(
            session.id,
            total_files=len(entries),
            total_size_bytes=sum(e.size_bytes for e in entries),
            conn=conn,
        )
        return session.id


def _entry(
    path: Path,
    *,
    size_bytes: int,
    modified_at: datetime | None = None,
    accessed_at: datetime | None = None,
) -> FileEntry:
    return FileEntry(
        name=path.name,
        path=path,
        extension=path.suffix.lower(),
        size_bytes=size_bytes,
        created_at=modified_at,
        modified_at=modified_at,
        accessed_at=accessed_at,
    )


def test_extension_stats_including_missing_and_uncommon_extensions(tmp_path: Path) -> None:
    """Extension analytics groups standard, uncommon, and no-extension files accurately."""
    root = (tmp_path / "ext_root").resolve()
    ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    entries = [
        _entry(root / "photo.png", size_bytes=300, modified_at=ts),
        _entry(root / "banner.png", size_bytes=200, modified_at=ts),
        _entry(root / "README", size_bytes=100, modified_at=ts),
        _entry(root / ".gitignore", size_bytes=50, modified_at=ts),
        _entry(root / "custom.xyz99", size_bytes=350, modified_at=ts),
    ]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        session_id = _persist_synthetic_session(db, root, entries)
        analytics = StorageAnalyticsEngine(db)
        stats = analytics.get_extension_stats(session_id)

        by_ext = {item.extension: item for item in stats}
        assert set(by_ext) == {".png", "", ".xyz99"}
        assert by_ext[".png"].file_count == 2
        assert by_ext[".png"].total_size_bytes == 500
        assert by_ext[""].file_count == 2
        assert by_ext[""].total_size_bytes == 150
        assert by_ext[".xyz99"].file_count == 1
        assert by_ext[".xyz99"].total_size_bytes == 350

        # Sorted descending by total_size_bytes
        assert [item.extension for item in stats] == [".png", ".xyz99", ""]
        assert sum(item.share_of_bytes for item in stats) == pytest.approx(1.0)
        assert json.loads(json.dumps([item.to_dict() for item in stats]))[0]["extension"] == ".png"


def test_largest_files_sorting_and_limits(tmp_path: Path) -> None:
    """Largest files analysis orders descending by size and respects configurable limits."""
    root = (tmp_path / "largest").resolve()
    ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    entries = [
        _entry(root / "small.txt", size_bytes=10, modified_at=ts),
        _entry(root / "b_tie.bin", size_bytes=500, modified_at=ts),
        _entry(root / "a_tie.bin", size_bytes=500, modified_at=ts),
        _entry(root / "huge.iso", size_bytes=5000, modified_at=ts),
    ]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        session_id = _persist_synthetic_session(db, root, entries)
        analytics = StorageAnalyticsEngine(db)

        assert analytics.get_largest_files(session_id, limit=0) == []

        top3 = analytics.get_largest_files(session_id, limit=3)
        assert [f.name for f in top3] == ["huge.iso", "a_tie.bin", "b_tie.bin"]
        assert [f.size_bytes for f in top3] == [5000, 500, 500]
        assert top3[0].extension == ".iso"
        assert top3[0].path == root / "huge.iso"

        with pytest.raises(ValueError, match="limit"):
            analytics.get_largest_files(session_id, limit=-1)


def test_nested_folder_aggregation_without_double_counting(tmp_path: Path) -> None:
    """Direct folder sizes partition files disjointly and match total session bytes."""
    root = (tmp_path / "tree").resolve()
    empty_leaf = root / "empty_leaf"
    intermediate_only = root / "intermediate"
    deep = intermediate_only / "deep"
    sibling = root / "sibling"
    empty_leaf.mkdir(parents=True)
    deep.mkdir(parents=True)
    sibling.mkdir(parents=True)

    (root / "top.txt").write_bytes(b"A" * 100)
    (deep / "nested.bin").write_bytes(b"B" * 300)
    (sibling / "sib.dat").write_bytes(b"C" * 200)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        scan_report = ScanService(db).run_scan(root)
        analytics = StorageAnalyticsEngine(db)

        folder_report = analytics.get_folder_stats(scan_report.session.id)
        assert folder_report.total_files == 3
        assert folder_report.total_size_bytes == 600

        # Direct metrics must sum cleanly with zero double counting
        assert sum(f.direct_file_count for f in folder_report.folders) == 3
        assert sum(f.direct_size_bytes for f in folder_report.folders) == 600

        by_path = {f.folder_path: f for f in folder_report.folders}
        assert by_path[root].depth == 0
        assert by_path[root].parent_path is None
        assert by_path[root].direct_file_count == 1
        assert by_path[root].direct_size_bytes == 100
        assert by_path[root].recursive_file_count == 3
        assert by_path[root].recursive_size_bytes == 600

        assert by_path[intermediate_only].depth == 1
        assert by_path[intermediate_only].parent_path == root
        assert by_path[intermediate_only].direct_file_count == 0
        assert by_path[intermediate_only].direct_size_bytes == 0
        assert by_path[intermediate_only].recursive_file_count == 1
        assert by_path[intermediate_only].recursive_size_bytes == 300

        assert by_path[deep].depth == 2
        assert by_path[deep].direct_size_bytes == 300
        assert by_path[deep].recursive_size_bytes == 300

        # Completely empty leaf folders with no descendant files have no persisted rows
        assert empty_leaf not in by_path

        shallow = analytics.get_folder_stats(scan_report.session.id, max_depth=1)
        assert all(f.depth <= 1 for f in shallow.folders)
        assert shallow.total_size_bytes == 600


def test_age_analysis_exact_boundaries_future_null_and_ignores_atime(tmp_path: Path) -> None:
    """Age buckets use strict [min, max) boundaries on modified_at and ignore accessed_at."""
    root = (tmp_path / "ages").resolve()
    ref = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)

    entries = [
        # Future timestamp -> 0-<30d
        _entry(root / "future.txt", size_bytes=10, modified_at=ref + timedelta(days=5)),
        # 29d 23h 59m 59s -> 0-<30d
        _entry(
            root / "just_under_30.txt",
            size_bytes=20,
            modified_at=ref - timedelta(days=30) + timedelta(seconds=1),
        ),
        # Exactly 30 days -> 30-<90d
        _entry(root / "exact_30.txt", size_bytes=30, modified_at=ref - timedelta(days=30)),
        # 89d 23h 59m 59.999s -> 30-<90d
        _entry(
            root / "just_under_90.txt",
            size_bytes=40,
            modified_at=ref - timedelta(days=90) + timedelta(milliseconds=1),
        ),
        # Exactly 90 days -> 90-<180d
        _entry(root / "exact_90.txt", size_bytes=50, modified_at=ref - timedelta(days=90)),
        # Exactly 180 days -> 180-<365d
        _entry(root / "exact_180.txt", size_bytes=60, modified_at=ref - timedelta(days=180)),
        # Exactly 365 days -> 365d+
        _entry(root / "exact_365.txt", size_bytes=70, modified_at=ref - timedelta(days=365)),
        # Old modified_at with recent accessed_at MUST stay in 365d+
        _entry(
            root / "old_mtime_recent_atime.txt",
            size_bytes=80,
            modified_at=ref - timedelta(days=400),
            accessed_at=ref,
        ),
        # Missing modified_at -> missing_timestamp_*
        _entry(root / "missing_mtime.txt", size_bytes=90, modified_at=None, accessed_at=ref),
    ]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        session_id = _persist_synthetic_session(db, root, entries)
        analytics = StorageAnalyticsEngine(db)
        report = analytics.get_age_analysis(session_id, reference_time=ref)

        by_label = {b.label: b for b in report.buckets}
        assert [b.label for b in report.buckets] == [
            "0-<30d",
            "30-<90d",
            "90-<180d",
            "180-<365d",
            "365d+",
        ]
        assert by_label["0-<30d"].file_count == 2
        assert by_label["0-<30d"].total_size_bytes == 30
        assert by_label["30-<90d"].file_count == 2
        assert by_label["30-<90d"].total_size_bytes == 70
        assert by_label["90-<180d"].file_count == 1
        assert by_label["90-<180d"].total_size_bytes == 50
        assert by_label["180-<365d"].file_count == 1
        assert by_label["180-<365d"].total_size_bytes == 60
        assert by_label["365d+"].file_count == 2
        assert by_label["365d+"].total_size_bytes == 150
        assert report.missing_timestamp_count == 1
        assert report.missing_timestamp_size_bytes == 90

        # Invalid thresholds rejected
        with pytest.raises(ValueError, match="at least one"):
            analytics.get_age_analysis(session_id, thresholds_days=[])
        with pytest.raises(ValueError, match="strictly increasing"):
            analytics.get_age_analysis(session_id, thresholds_days=[30, 30])
        with pytest.raises(ValueError, match="positive integers"):
            analytics.get_age_analysis(session_id, thresholds_days=[-5])


def test_storage_categories_and_custom_mapping(tmp_path: Path) -> None:
    """Category analytics classifies all 8 categories and supports custom mappings."""
    root = (tmp_path / "cats").resolve()
    ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    entries = [
        _entry(root / "pic.JPG", size_bytes=100, modified_at=ts),
        _entry(root / "clip.mp4", size_bytes=200, modified_at=ts),
        _entry(root / "song.mp3", size_bytes=50, modified_at=ts),
        _entry(root / "doc.pdf", size_bytes=150, modified_at=ts),
        _entry(root / "pkg.zip", size_bytes=80, modified_at=ts),
        _entry(root / "setup.exe", size_bytes=300, modified_at=ts),
        _entry(root / "app.py", size_bytes=70, modified_at=ts),
        _entry(root / "blob.weird", size_bytes=40, modified_at=ts),
        _entry(root / "README", size_bytes=10, modified_at=ts),
    ]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        session_id = _persist_synthetic_session(db, root, entries)
        analytics = StorageAnalyticsEngine(db)
        stats = analytics.get_category_stats(session_id)

        by_cat = {item.category: item for item in stats}
        assert set(by_cat) == set(STORAGE_CATEGORIES)
        assert by_cat["Images"].total_size_bytes == 100
        assert by_cat["Videos"].total_size_bytes == 200
        assert by_cat["Audio"].total_size_bytes == 50
        assert by_cat["Documents"].total_size_bytes == 150
        assert by_cat["Archives"].total_size_bytes == 80
        assert by_cat["Applications"].total_size_bytes == 300
        assert by_cat["Code"].total_size_bytes == 70
        assert by_cat["Other"].file_count == 2
        assert by_cat["Other"].total_size_bytes == 50

        custom = CategoryMapper({"Code": [".weird", "no_dot"]})
        custom_stats = {
            s.category: s for s in analytics.get_category_stats(session_id, category_mapper=custom)
        }
        assert custom_stats["Code"].total_size_bytes == 40
        assert custom_stats["Other"].total_size_bytes == 960

        with pytest.raises(ValueError, match="Unknown storage category"):
            CategoryMapper({"InvalidCat": [".txt"]})
        with pytest.raises(ValueError, match="multiple categories"):
            CategoryMapper({"Code": [".txt"], "Documents": [".txt"]})


def test_empty_scan_session_analytics(tmp_path: Path) -> None:
    """All analytics methods return valid empty structures for zero-file sessions."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        s1 = ScanService(db).run_scan(empty_dir).session.id
        s2 = ScanService(db).run_scan(empty_dir).session.id
        analytics = StorageAnalyticsEngine(db)

        assert analytics.get_extension_stats(s1) == []
        assert analytics.get_largest_files(s1) == []

        folders = analytics.get_folder_stats(s1)
        assert folders.total_files == 0
        assert folders.total_size_bytes == 0
        assert folders.folders == ()

        age = analytics.get_age_analysis(s1)
        assert all(b.file_count == 0 for b in age.buckets)
        assert age.missing_timestamp_count == 0

        cats = analytics.get_category_stats(s1)
        assert len(cats) == len(STORAGE_CATEGORIES)
        assert all(c.file_count == 0 and c.total_size_bytes == 0 for c in cats)

        diff = analytics.compare_sessions(s1, s2)
        assert diff.added_count == 0
        assert diff.removed_count == 0
        assert diff.changed_count == 0
        assert diff.unchanged_count == 0
        assert diff.net_size_delta_bytes == 0


def test_historical_session_comparison_and_fallback_join(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Historical comparison detects added, removed, changed, and unchanged observations."""
    target = (tmp_path / "repo").resolve()
    target.mkdir()
    stable = target / "stable.txt"
    modified = target / "modified.txt"
    removed = target / "removed.txt"

    stable.write_bytes(b"12345")
    modified.write_bytes(b"old")
    removed.write_bytes(b"gone")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        service = ScanService(db)
        r1 = service.run_scan(target)
        # Identical repeat scan -> 0 diff
        r_repeat = service.run_scan(target)

        # Mutate before Scan 2
        modified.write_bytes(b"new-content")
        removed.unlink()
        added = target / "added.py"
        added.write_bytes(b"print(1)")
        r2 = service.run_scan(target)

        analytics = StorageAnalyticsEngine(db)

        same_diff = analytics.compare_sessions(r1.session.id, r_repeat.session.id)
        assert same_diff.added_count == 0
        assert same_diff.removed_count == 0
        assert same_diff.changed_count == 0
        assert same_diff.unchanged_count == 3
        assert same_diff.net_size_delta_bytes == 0

        diff = analytics.compare_sessions(r1.session.id, r2.session.id)
        assert diff.same_root is True
        assert diff.added_count == 1
        assert diff.removed_count == 1
        assert diff.changed_count == 1
        assert diff.unchanged_count == 1
        assert diff.unchanged_size_bytes == 5
        assert diff.total_added_bytes == 8
        assert diff.total_removed_bytes == 4
        assert diff.net_size_delta_bytes == (8 + 11) - (4 + 3)
        assert diff.added[0].name == "added.py"
        assert diff.removed[0].name == "removed.txt"
        assert diff.changed[0].size_delta_bytes == 8
        assert "provisional" in diff.limitations_note.lower()

        # Verify SQLite < 3.39 fallback query produces identical results
        monkeypatch.setattr(analytics_queries, "supports_full_outer_join", lambda: False)
        fallback_diff = analytics.compare_sessions(r1.session.id, r2.session.id)
        assert fallback_diff == diff

        # Cross-root comparison sets same_root=False
        other_root = (tmp_path / "other").resolve()
        other_root.mkdir()
        r_other = service.run_scan(other_root)
        cross = analytics.compare_sessions(r1.session.id, r_other.session.id)
        assert cross.same_root is False
        assert cross.removed_count == 3


def test_compare_sessions_rejects_duplicate_observed_paths(tmp_path: Path) -> None:
    """Duplicate observed_path rows in a session raise AmbiguousPathError instead of multiplying."""
    root = (tmp_path / "dup_paths").resolve()
    ts1 = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    ts2 = datetime(2026, 12, 14, 11, 0, tzinfo=UTC)
    dup_path = root / "ambiguous.txt"

    with DatabaseManager(tmp_path / "ssg.db") as db:
        s1 = _persist_synthetic_session(
            db,
            root,
            [
                _entry(dup_path, size_bytes=10, modified_at=ts1),
                _entry(dup_path, size_bytes=20, modified_at=ts2),
            ],
        )
        s2 = _persist_synthetic_session(
            db,
            root,
            [_entry(dup_path, size_bytes=10, modified_at=ts1)],
        )

        analytics = StorageAnalyticsEngine(db)
        with pytest.raises(AmbiguousPathError, match="duplicate observed_path"):
            analytics.compare_sessions(s1, s2)


def test_large_dataset_analytics_and_invalid_session_ids(tmp_path: Path) -> None:
    """Analytics handles 2,500+ records cleanly and rejects invalid/missing session IDs."""
    target = (tmp_path / "large").resolve()
    folders = [target / f"dir_{i}" for i in range(5)]
    for f in folders:
        f.mkdir(parents=True)

    for idx in range(2500):
        ext = ".py" if idx % 2 == 0 else ".jpg"
        (folders[idx % 5] / f"item_{idx:04d}{ext}").write_bytes(b"x" * ((idx % 10) + 1))

    with DatabaseManager(tmp_path / "ssg.db") as db:
        report = ScanService(db, batch_size=500).run_scan(target)
        sid = report.session.id
        analytics = StorageAnalyticsEngine(db)

        exts = analytics.get_extension_stats(sid)
        assert sum(e.file_count for e in exts) == 2500

        top5 = analytics.get_largest_files(sid, limit=5)
        assert len(top5) == 5
        assert top5[0].size_bytes == 10

        folder_report = analytics.get_folder_stats(sid)
        assert folder_report.total_files == 2500
        assert sum(f.direct_file_count for f in folder_report.folders) == 2500
        assert sum(f.direct_size_bytes for f in folder_report.folders) == report.total_size_bytes

        # Bounded diff detail_limit still computes exact aggregate counts
        empty_dir = (tmp_path / "empty_cmp").resolve()
        empty_dir.mkdir()
        s_empty = ScanService(db).run_scan(empty_dir).session.id
        diff = analytics.compare_sessions(s_empty, sid, detail_limit=25)
        assert diff.added_count == 2500
        assert len(diff.added) == 25

        # Invalid & missing session IDs
        with pytest.raises(ValueError, match="positive integer"):
            analytics.get_extension_stats(0)
        with pytest.raises(ValueError, match="positive integer"):
            analytics.get_largest_files(-1)
        with pytest.raises(ValueError, match="positive integer"):
            analytics.get_folder_stats(True)  # type: ignore[arg-type]
        with pytest.raises(SessionNotFoundError):
            analytics.get_extension_stats(999999)
        with pytest.raises(SessionNotFoundError):
            analytics.compare_sessions(sid, 999999)
        with pytest.raises(SessionNotFoundError):
            analytics.compare_sessions(999999, sid)


def test_age_analysis_julianday_fallback_for_older_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SQLite < 3.42.0 julianday() fallback produces identical non-overlapping age buckets."""
    root = (tmp_path / "ages_fallback").resolve()
    # Non-noon reference time so Julian day has fractional parts
    ref = datetime(2026, 12, 14, 14, 37, 19, tzinfo=UTC)

    entries = [
        _entry(root / "future.txt", size_bytes=15, modified_at=ref + timedelta(hours=6)),
        _entry(
            root / "under_30.txt",
            size_bytes=25,
            modified_at=ref - timedelta(days=30) + timedelta(seconds=1),
        ),
        _entry(root / "exact_30.txt", size_bytes=35, modified_at=ref - timedelta(days=30)),
        _entry(
            root / "under_90.txt",
            size_bytes=45,
            modified_at=ref - timedelta(days=90) + timedelta(milliseconds=1),
        ),
        _entry(root / "exact_90.txt", size_bytes=55, modified_at=ref - timedelta(days=90)),
        _entry(root / "exact_180.txt", size_bytes=65, modified_at=ref - timedelta(days=180)),
        _entry(root / "exact_365.txt", size_bytes=75, modified_at=ref - timedelta(days=365)),
        _entry(root / "null_mtime.txt", size_bytes=85, modified_at=None, accessed_at=ref),
    ]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = _persist_synthetic_session(db, root, entries)
        analytics = StorageAnalyticsEngine(db)

        modern_report = analytics.get_age_analysis(sid, reference_time=ref)
        monkeypatch.setattr(analytics_queries, "supports_unixepoch_subsec", lambda: False)
        fallback_report = analytics.get_age_analysis(sid, reference_time=ref)

        assert fallback_report == modern_report
        by_label = {b.label: b for b in fallback_report.buckets}
        assert by_label["0-<30d"].file_count == 2
        assert by_label["30-<90d"].file_count == 2
        assert by_label["90-<180d"].file_count == 1
        assert by_label["180-<365d"].file_count == 1
        assert by_label["365d+"].file_count == 1
        assert fallback_report.missing_timestamp_count == 1
        assert fallback_report.missing_timestamp_size_bytes == 85


def test_historical_comparison_target_duplicates_self_compare_and_null_mtimes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Covers target duplicate paths, self-comparison, and NULL modified_at diff semantics."""
    root = (tmp_path / "hist_edges").resolve()
    ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        # 1. Target-session duplicate observed_path raises AmbiguousPathError
        clean_sid = _persist_synthetic_session(
            db,
            root,
            [_entry(root / "only.txt", size_bytes=10, modified_at=ts)],
        )
        dup_target_sid = _persist_synthetic_session(
            db,
            root,
            [
                _entry(root / "dup.txt", size_bytes=10, modified_at=ts),
                _entry(root / "dup.txt", size_bytes=20, modified_at=ts + timedelta(seconds=1)),
            ],
        )
        analytics = StorageAnalyticsEngine(db)
        with pytest.raises(AmbiguousPathError, match="duplicate observed_path"):
            analytics.compare_sessions(clean_sid, dup_target_sid)

        # 2. NULL vs NULL (unchanged / changed size) and NULL vs real timestamp (changed)
        b_sid = _persist_synthetic_session(
            db,
            root,
            [
                _entry(root / "null_same.txt", size_bytes=10, modified_at=None),
                _entry(root / "null_resized.txt", size_bytes=10, modified_at=None),
                _entry(root / "null_to_ts.txt", size_bytes=50, modified_at=None),
                _entry(root / "ts_to_null.txt", size_bytes=60, modified_at=ts),
            ],
        )
        t_sid = _persist_synthetic_session(
            db,
            root,
            [
                _entry(root / "null_same.txt", size_bytes=10, modified_at=None),
                _entry(root / "null_resized.txt", size_bytes=25, modified_at=None),
                _entry(root / "null_to_ts.txt", size_bytes=50, modified_at=ts),
                _entry(root / "ts_to_null.txt", size_bytes=60, modified_at=None),
            ],
        )

        # Self-comparison on both FULL OUTER JOIN and fallback
        self_diff = analytics.compare_sessions(b_sid, b_sid)
        assert self_diff.added_count == 0
        assert self_diff.removed_count == 0
        assert self_diff.changed_count == 0
        assert self_diff.unchanged_count == 4
        assert self_diff.net_size_delta_bytes == 0

        diff_full = analytics.compare_sessions(b_sid, t_sid)
        assert diff_full.added_count == 0
        assert diff_full.removed_count == 0
        assert diff_full.unchanged_count == 1
        assert diff_full.unchanged_size_bytes == 10
        assert diff_full.changed_count == 3
        assert {c.path.name for c in diff_full.changed} == {
            "null_resized.txt",
            "null_to_ts.txt",
            "ts_to_null.txt",
        }
        assert diff_full.net_size_delta_bytes == 15

        monkeypatch.setattr(analytics_queries, "supports_full_outer_join", lambda: False)
        assert analytics.compare_sessions(b_sid, b_sid) == self_diff
        assert analytics.compare_sessions(b_sid, t_sid) == diff_full


def test_folder_analytics_unusual_names_limits_depths_and_outside_root(tmp_path: Path) -> None:
    """Folder analytics handles unusual names, limit/max_depth, and paths outside root."""
    root = (tmp_path / "unusual root").resolve()
    special_a = root / "release #1" / "build [v2]"
    special_b = root / "报告_📁"
    special_a.mkdir(parents=True)
    special_b.mkdir(parents=True)

    (root / "root file.txt").write_bytes(b"A" * 50)
    (special_a / "notes #2 [final].md").write_bytes(b"B" * 200)
    (special_b / "data.csv").write_bytes(b"C" * 100)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        analytics = StorageAnalyticsEngine(db)

        full = analytics.get_folder_stats(sid)
        assert full.total_files == 3
        assert full.total_size_bytes == 350
        assert sum(f.direct_size_bytes for f in full.folders) == 350
        by_path = {f.folder_path: f for f in full.folders}
        assert by_path[special_a].depth == 2
        assert by_path[special_a].direct_size_bytes == 200
        assert by_path[special_b].depth == 1
        assert by_path[special_b].direct_size_bytes == 100

        # max_depth=0 returns only root_path
        depth_0 = analytics.get_folder_stats(sid, max_depth=0)
        assert [f.folder_path for f in depth_0.folders] == [root]
        assert depth_0.folders[0].recursive_size_bytes == 350

        # limit=0 and limit=2
        limited_0 = analytics.get_folder_stats(sid, limit=0)
        assert limited_0.folders == ()
        assert limited_0.total_size_bytes == 350
        limited_2 = analytics.get_folder_stats(sid, limit=2)
        assert len(limited_2.folders) == 2

        with pytest.raises(ValueError, match="max_depth"):
            analytics.get_folder_stats(sid, max_depth=-1)
        with pytest.raises(ValueError, match="limit"):
            analytics.get_folder_stats(sid, limit=-1)

        # Synthetic path outside scan root must not infinite-loop or corrupt totals
        outside_file = (tmp_path / "outside_dir" / "stray.bin").resolve()
        inside_file = (root / "inside.bin").resolve()
        ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
        ext_sid = _persist_synthetic_session(
            db,
            root,
            [
                _entry(inside_file, size_bytes=120, modified_at=ts),
                _entry(outside_file, size_bytes=80, modified_at=ts),
            ],
        )
        outside_report = analytics.get_folder_stats(ext_sid)
        assert outside_report.total_files == 2
        assert outside_report.total_size_bytes == 200
        assert sum(f.direct_size_bytes for f in outside_report.folders) == 200
        outside_by_path = {f.folder_path: f for f in outside_report.folders}
        assert outside_by_path[outside_file.parent].depth == 0
        assert outside_by_path[outside_file.parent].parent_path is None
        assert outside_by_path[outside_file.parent].direct_size_bytes == 80
        assert outside_by_path[root].recursive_size_bytes == 120


def test_analytics_serialization_read_only_and_closed_db(tmp_path: Path) -> None:
    """All reports serialize to JSON, read_connection blocks writes, and closed DB fails cleanly."""
    root = (tmp_path / "serialize_root").resolve()
    sub = root / "sub"
    sub.mkdir(parents=True)
    (root / "a.py").write_bytes(b"1234")
    (sub / "b.png").write_bytes(b"123456")

    db_file = tmp_path / "ssg.db"
    with DatabaseManager(db_file) as db:
        service = ScanService(db)
        r1 = service.run_scan(root)
        (sub / "c.txt").write_bytes(b"12345678")
        r2 = service.run_scan(root)

        analytics = StorageAnalyticsEngine(db)
        folder_json = json.loads(json.dumps(analytics.get_folder_stats(r2.session.id).to_dict()))
        age_json = json.loads(json.dumps(analytics.get_age_analysis(r2.session.id).to_dict()))
        cat_json = json.loads(
            json.dumps([c.to_dict() for c in analytics.get_category_stats(r2.session.id)])
        )
        diff_json = json.loads(
            json.dumps(analytics.compare_sessions(r1.session.id, r2.session.id).to_dict())
        )

        assert folder_json["total_size_bytes"] == 18
        assert len(age_json["buckets"]) == 5
        assert len(cat_json) == len(STORAGE_CATEGORIES)
        assert diff_json["added_count"] == 1
        assert diff_json["added"][0]["name"] == "c.txt"

        # Confirm read_connection prevents writes while analytics runs
        with (
            pytest.raises(DatabaseError, match="readonly"),
            db.read_connection() as conn,
        ):
            conn.execute("DELETE FROM scan_file_records")

        assert ScanFileRecordsRepository(db).count_by_session(r2.session.id) == 3

    # Closed DatabaseManager raises DatabaseClosedError across all analytics methods
    closed_analytics = StorageAnalyticsEngine(db)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.get_extension_stats(r1.session.id)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.get_largest_files(r1.session.id)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.get_folder_stats(r1.session.id)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.get_age_analysis(r1.session.id)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.get_category_stats(r1.session.id)
    with pytest.raises(DatabaseClosedError):
        closed_analytics.compare_sessions(r1.session.id, r2.session.id)
