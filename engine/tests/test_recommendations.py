"""Comprehensive tests for Phase 6 Storage Recommendations Engine."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ssg_engine import CancellationToken, FileEntry, ScanService
from ssg_engine.analytics import SessionNotFoundError, StorageAnalyticsEngine
from ssg_engine.analytics import queries as analytics_queries
from ssg_engine.db import (
    DatabaseClosedError,
    DatabaseManager,
    FilesRepository,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
)
from ssg_engine.duplicates import (
    DuplicateDetectionReport,
    DuplicateDetector,
    DuplicateFileEntry,
    DuplicateFileError,
    DuplicateGroup,
    FileHasher,
    FileHashResult,
    IncompleteSessionError,
)
from ssg_engine.recommendations import (
    ConfidenceLevel,
    RecommendationCategory,
    RecommendationConfig,
    RecommendationPriority,
    StorageRecommendationEngine,
)


def _persist_synthetic_session(
    db: DatabaseManager,
    root_path: Path,
    entries: list[FileEntry],
    *,
    status: str = "completed",
) -> int:
    sessions_repo = ScanSessionsRepository(db)
    files_repo = FilesRepository(db)
    records_repo = ScanFileRecordsRepository(db)

    with db.write_transaction() as conn:
        session = sessions_repo.create(root_path, status="running", conn=conn)
        if entries:
            file_rows = files_repo.create_batch(entries, conn=conn)
            records_repo.create_batch(
                session.id,
                list(zip((f.id for f in file_rows), entries, strict=True)),
                conn=conn,
            )
        if status != "running":
            sessions_repo.complete(
                session.id,
                status=status,  # type: ignore[arg-type]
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


def test_large_files_thresholds_priorities_and_null_recovery(tmp_path: Path) -> None:
    """LARGE_FILES emits size-based review priorities and keeps estimated_recoverable_bytes None."""
    root = (tmp_path / "large_root").resolve()
    ref_time = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    entries = [
        _entry(root / "huge.iso", size_bytes=10_000, modified_at=ref_time),
        _entry(root / "medium.bin", size_bytes=2_500, modified_at=ref_time),
        _entry(root / "small_above.bin", size_bytes=1_000, modified_at=ref_time),
        _entry(root / "below_threshold.txt", size_bytes=999, modified_at=ref_time),
    ]
    # Add small padding files (< min_bytes) so total_bytes >= 50,000 keeps shares low
    for idx in range(75):
        entries.append(_entry(root / f"pad_{idx}.txt", size_bytes=500, modified_at=ref_time))

    cfg = RecommendationConfig(
        large_file_min_bytes=1_000,
        large_file_medium_bytes=2_500,
        large_file_high_bytes=9_000,
        old_file_min_bytes=100_000,
        heavy_category_min_bytes=1_000_000,
        heavy_folder_min_bytes=1_000_000,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = _persist_synthetic_session(db, root, entries)
        report = StorageRecommendationEngine(db).recommend(
            sid,
            config=cfg,
            include_duplicates=False,
            reference_time=ref_time,
        )

        large_recs = [
            r for r in report.recommendations if r.category == RecommendationCategory.LARGE_FILES
        ]
        by_name = {r.affected_paths[0].name: r for r in large_recs}
        assert set(by_name) == {"huge.iso", "medium.bin", "small_above.bin"}
        assert by_name["huge.iso"].priority == RecommendationPriority.HIGH
        assert by_name["medium.bin"].priority == RecommendationPriority.MEDIUM
        assert by_name["small_above.bin"].priority == RecommendationPriority.LOW
        for rec in large_recs:
            assert rec.estimated_recoverable_bytes is None
            assert rec.total_observed_bytes > 0
            assert rec.confidence == ConfidenceLevel.HIGH
            assert rec.evidence.rule_name == "large_file_size_threshold"
            assert "safe to delete" not in rec.explanation.lower()

        zero_max_cfg = RecommendationConfig(
            large_file_min_bytes=1_000,
            large_file_medium_bytes=2_500,
            large_file_high_bytes=9_000,
            large_file_max_items=0,
            old_file_min_bytes=100_000,
            heavy_category_min_bytes=1_000_000,
            heavy_folder_min_bytes=1_000_000,
        )
        zero_max_report = StorageRecommendationEngine(db).recommend(
            sid,
            config=zero_max_cfg,
            include_duplicates=False,
            reference_time=ref_time,
        )
        assert not any(
            r.category == RecommendationCategory.LARGE_FILES
            for r in zero_max_report.recommendations
        )

    # Share-triggered priorities: high byte thresholds, triggered solely by 20% and 5% shares
    share_root = (tmp_path / "share_large_root").resolve()
    share_entries = [
        _entry(
            share_root / "twenty_pct.bin", size_bytes=2_000, modified_at=ref_time
        ),  # 20% -> HIGH
        _entry(share_root / "five_pct.bin", size_bytes=500, modified_at=ref_time),  # 5% -> MEDIUM
        _entry(share_root / "rest.bin", size_bytes=7_500, modified_at=ref_time),
    ]
    share_cfg = RecommendationConfig(
        large_file_min_bytes=400,
        large_file_medium_bytes=100_000,
        large_file_high_bytes=1_000_000,
        old_file_min_bytes=1_000_000,
        heavy_category_min_bytes=1_000_000,
        heavy_folder_min_bytes=1_000_000,
    )
    with DatabaseManager(tmp_path / "share.db") as share_db:
        share_sid = _persist_synthetic_session(share_db, share_root, share_entries)
        share_rep = StorageRecommendationEngine(share_db).recommend(
            share_sid,
            config=share_cfg,
            include_duplicates=False,
            reference_time=ref_time,
        )
        by_share_name = {
            r.affected_paths[0].name: r
            for r in share_rep.recommendations
            if r.category == RecommendationCategory.LARGE_FILES
        }
        assert by_share_name["twenty_pct.bin"].priority == RecommendationPriority.HIGH
        assert by_share_name["five_pct.bin"].priority == RecommendationPriority.MEDIUM


def test_old_files_age_boundaries_future_missing_and_ignores_atime(tmp_path: Path) -> None:
    """OLD_FILES respects exact day boundaries, excludes NULL/future mtime, ignores atime."""
    root = (tmp_path / "age_root").resolve()
    ref_time = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    exact_180d = ref_time - timedelta(days=180)
    under_180d = ref_time - timedelta(days=179, hours=23)
    very_old_400d = ref_time - timedelta(days=400)
    future_ts = ref_time + timedelta(days=10)

    exact_365d = ref_time - timedelta(days=365)

    entries = [
        # Very old + significant size -> HIGH
        _entry(
            root / "old_archive.zip",
            size_bytes=5_000,
            modified_at=very_old_400d,
            accessed_at=ref_time,  # Recent atime must NOT suppress OLD_FILES
        ),
        # Exact 365-day boundary + small size (< significant_bytes) -> MEDIUM
        _entry(
            root / "exact_365_small.dat",
            size_bytes=1_200,
            modified_at=exact_365d,
            accessed_at=ref_time,
        ),
        # Old but below old_file_min_bytes (1000 - 1 = 999) -> excluded
        _entry(
            root / "old_too_small.dat",
            size_bytes=999,
            modified_at=very_old_400d,
        ),
        # Exact 180-day boundary -> included
        _entry(
            root / "boundary_180.dat",
            size_bytes=1_000,
            modified_at=exact_180d,
            accessed_at=ref_time,
        ),
        # 179d 23h -> excluded
        _entry(root / "just_under.dat", size_bytes=2_000, modified_at=under_180d),
        # Future modified_at -> excluded
        _entry(root / "future_clock.dat", size_bytes=5_000, modified_at=future_ts),
        # Missing modified_at -> excluded from OLD_FILES, reported in missing timestamp metrics
        _entry(root / "missing_mtime.dat", size_bytes=4_000, modified_at=None),
    ]
    for idx in range(6):
        entries.append(_entry(root / f"recent_{idx}.txt", size_bytes=10_000, modified_at=ref_time))

    cfg = RecommendationConfig(
        large_file_min_bytes=1_000_000,
        old_file_min_age_days=180,
        old_file_high_age_days=365,
        old_file_min_bytes=1_000,
        old_file_significant_bytes=4_000,
        heavy_category_min_bytes=1_000_000,
        heavy_folder_min_bytes=1_000_000,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = _persist_synthetic_session(db, root, entries)
        engine = StorageRecommendationEngine(db)
        report = engine.recommend(
            sid,
            config=cfg,
            include_duplicates=False,
            reference_time=ref_time,
        )

        old_recs = [
            r for r in report.recommendations if r.category == RecommendationCategory.OLD_FILES
        ]
        by_name = {r.affected_paths[0].name: r for r in old_recs}
        assert set(by_name) == {"old_archive.zip", "exact_365_small.dat", "boundary_180.dat"}
        assert by_name["old_archive.zip"].priority == RecommendationPriority.HIGH
        assert by_name["exact_365_small.dat"].priority == RecommendationPriority.MEDIUM
        assert by_name["boundary_180.dat"].priority == RecommendationPriority.LOW
        for rec in old_recs:
            assert rec.estimated_recoverable_bytes is None
            assert rec.confidence == ConfidenceLevel.MEDIUM
            assert "does not prove" in rec.explanation.lower()

        assert report.missing_modified_timestamp_files == 1
        assert report.missing_modified_timestamp_bytes == 4_000

        # Also test SQLite julianday() fallback compatibility path
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(analytics_queries, "supports_unixepoch_subsec", lambda: False)
            fallback_report = engine.recommend(
                sid,
                config=cfg,
                include_duplicates=False,
                reference_time=ref_time,
            )
            fallback_names = {
                r.affected_paths[0].name
                for r in fallback_report.recommendations
                if r.category == RecommendationCategory.OLD_FILES
            }
            assert fallback_names == {
                "old_archive.zip",
                "exact_365_small.dat",
                "boundary_180.dat",
            }


def test_duplicate_estimates_overlaps_and_safe_language(tmp_path: Path) -> None:
    """Real scan + duplicate detection reuses Phase 5 without overlapping recovery math."""
    root = (tmp_path / "dup_rec_root").resolve()
    sub = root / "archive_folder"
    sub.mkdir(parents=True)

    payload = b"DUP_BLOCK_" * 300  # 3,000 B
    f1 = root / "copy_one.bin"
    f2 = sub / "copy_two.bin"
    old_big = sub / "old_large_unique.dat"
    f1.write_bytes(payload)
    f2.write_bytes(payload)
    old_big.write_bytes(b"UNIQUE_" * 1_000)  # 7,000 B

    old_epoch = datetime(2024, 1, 1, 0, 0, tzinfo=UTC).timestamp()
    os.utime(f1, (old_epoch, old_epoch))
    os.utime(old_big, (old_epoch, old_epoch))
    before_state = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (f1, f2, old_big)}

    cfg = RecommendationConfig(
        large_file_min_bytes=2_500,
        large_file_medium_bytes=5_000,
        large_file_high_bytes=6_500,
        old_file_min_age_days=180,
        old_file_high_age_days=365,
        old_file_min_bytes=2_500,
        old_file_significant_bytes=6_000,
        duplicate_medium_bytes=2_000,
        duplicate_high_bytes=5_000,
        heavy_category_min_bytes=5_000,
        heavy_category_min_share=0.20,
        heavy_folder_min_bytes=5_000,
        heavy_folder_min_share=0.20,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        ref_time = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
        report = StorageRecommendationEngine(db).recommend(
            sid,
            config=cfg,
            reference_time=ref_time,
        )

        assert report.cancelled is False
        assert report.duplicate_detection_complete is True
        assert report.confirmed_duplicate_recoverable_bytes == 3_000

        dup_recs = [
            r
            for r in report.recommendations
            if r.category == RecommendationCategory.DUPLICATE_FILES
        ]
        assert len(dup_recs) == 1
        dup_rec = dup_recs[0]
        assert dup_rec.estimated_recoverable_bytes == 3_000
        assert dup_rec.total_observed_bytes == 6_000
        assert dup_rec.confidence == ConfidenceLevel.HIGH
        assert len(dup_rec.affected_groups) == 1

        # Non-duplicate categories keep estimated_recoverable_bytes=None even when overlapping
        non_dup = [
            r
            for r in report.recommendations
            if r.category != RecommendationCategory.DUPLICATE_FILES
        ]
        assert non_dup
        assert all(r.estimated_recoverable_bytes is None for r in non_dup)

        # f1 appears in LARGE_FILES, OLD_FILES, and DUPLICATE_FILES -> overlap note annotated
        f1_recs = [
            r
            for r in report.recommendations
            if f1 in r.affected_paths
            and r.category
            in {
                RecommendationCategory.LARGE_FILES,
                RecommendationCategory.OLD_FILES,
                RecommendationCategory.DUPLICATE_FILES,
            }
        ]
        assert len(f1_recs) == 3
        assert all(r.uncertainty_note and "overlap" in r.uncertainty_note.lower() for r in f1_recs)

        serialized = json.dumps(report.to_dict()).lower()
        assert "safe to delete" not in serialized
        assert "automatically" not in serialized

    # Strictly read-only: every scanned file untouched in content and mtime_ns
    for target_file, expected_state in before_state.items():
        assert (target_file.read_bytes(), target_file.stat().st_mtime_ns) == expected_state


def test_hard_links_and_unknown_physical_identity_conservative(tmp_path: Path) -> None:
    """Hard-link-only groups produce 0 duplicate recs; unknown ID sets recoverable_bytes=None."""
    root = (tmp_path / "hl_unknown").resolve()
    root.mkdir()
    hl_a = root / "hl_a.bin"
    hl_b = root / "hl_b.bin"
    uk_a = root / "uk_a.bin"
    uk_b = root / "uk_b.bin"
    hl_a.write_bytes(b"HL_" * 100)
    hl_b.write_bytes(b"HL_" * 100)
    uk_a.write_bytes(b"UK_" * 200)
    uk_b.write_bytes(b"UK_" * 200)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        real_hasher = FileHasher()

        class _MixedIdentityHasher:
            chunk_size = real_hasher.chunk_size
            partial_chunk_size = real_hasher.partial_chunk_size

            def _map(self, path: Path, res: FileHashResult | None) -> FileHashResult | None:
                if res is None:
                    return None
                if path in (hl_a, hl_b):
                    return FileHashResult(
                        digest=res.digest,
                        size_bytes=res.size_bytes,
                        modified_at=res.modified_at,
                        mtime_ns=res.mtime_ns,
                        device_id=1,
                        inode=101,
                        nlink=2,
                        physical_identity_known=True,
                        bytes_read=res.bytes_read,
                    )
                return FileHashResult(
                    digest=res.digest,
                    size_bytes=res.size_bytes,
                    modified_at=res.modified_at,
                    mtime_ns=res.mtime_ns,
                    device_id=None,
                    inode=None,
                    nlink=2,
                    physical_identity_known=False,
                    bytes_read=res.bytes_read,
                )

            def hash_partial(self, p: str | Path, *a: Any, **kw: Any) -> FileHashResult | None:
                return self._map(Path(p), real_hasher.hash_partial(p, *a, **kw))

            def hash_full(self, p: str | Path, *a: Any, **kw: Any) -> FileHashResult | None:
                return self._map(Path(p), real_hasher.hash_full(p, *a, **kw))

            def verify_metadata(self, p: str | Path, *a: Any, **kw: Any) -> FileHashResult | None:
                return self._map(Path(p), real_hasher.verify_metadata(p, *a, **kw))

        detector = DuplicateDetector(db, hasher=_MixedIdentityHasher())  # type: ignore[arg-type]
        cfg = RecommendationConfig(
            large_file_min_bytes=1_000_000,
            old_file_min_bytes=1_000_000,
            heavy_category_min_bytes=1_000_000,
            heavy_folder_min_bytes=1_000_000,
            duplicate_medium_bytes=500,
            duplicate_high_bytes=1_000,
        )
        report = StorageRecommendationEngine(db, duplicate_detector=detector).recommend(
            sid,
            config=cfg,
        )

        assert report.has_uncertain_duplicate_estimates is True
        assert report.confirmed_duplicate_recoverable_bytes == 0

        dup_recs = [
            r
            for r in report.recommendations
            if r.category == RecommendationCategory.DUPLICATE_FILES
        ]
        # Hard-link-only group excluded; unknown ID sets recoverable=None & LOW confidence
        assert len(dup_recs) == 1
        rec = dup_recs[0]
        assert set(rec.affected_paths) == {uk_a, uk_b}
        assert rec.estimated_recoverable_bytes is None
        assert rec.confidence == ConfidenceLevel.LOW
        assert rec.priority == RecommendationPriority.HIGH
        assert rec.uncertainty_note and "st_dev, st_ino" in rec.uncertainty_note


def test_storage_heavy_categories_and_nested_folders_non_additive(tmp_path: Path) -> None:
    """Category shares and nested folder subtrees trigger accurately without double counting."""
    root = (tmp_path / "cat_dir_root").resolve()
    parent_dir = root / "media"
    child_dir = parent_dir / "raw_video"
    below_sub = root / "small_notes"
    ts = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

    entries = [
        _entry(child_dir / "clip.mp4", size_bytes=6_000, modified_at=ts),
        _entry(parent_dir / "photo.png", size_bytes=2_000, modified_at=ts),
        _entry(root / "notes.txt", size_bytes=1_500, modified_at=ts),
        # Subfolder and Code category intentionally below thresholds
        _entry(below_sub / "snippet.py", size_bytes=500, modified_at=ts),
    ]
    cfg = RecommendationConfig(
        large_file_min_bytes=1_000_000,
        old_file_min_bytes=1_000_000,
        heavy_category_min_bytes=1_500,
        heavy_category_min_share=0.15,
        heavy_category_medium_share=0.25,
        heavy_category_high_share=0.50,
        heavy_folder_min_bytes=5_000,
        heavy_folder_min_share=0.20,
        heavy_folder_medium_share=0.40,
        heavy_folder_high_share=0.75,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = _persist_synthetic_session(db, root, entries)
        report = StorageRecommendationEngine(db).recommend(
            sid,
            config=cfg,
            include_duplicates=False,
            reference_time=ts,
        )

        cat_recs = {
            r.evidence.criteria_matched[0]: r
            for r in report.recommendations
            if r.category == RecommendationCategory.STORAGE_HEAVY_CATEGORIES
        }
        # Videos = 60% -> HIGH; Images = 20% -> LOW; Documents = 15% -> LOW; Code (5%) excluded
        assert set(cat_recs) == {"category=Videos", "category=Images", "category=Documents"}
        assert cat_recs["category=Videos"].priority == RecommendationPriority.HIGH
        assert cat_recs["category=Images"].priority == RecommendationPriority.LOW
        assert cat_recs["category=Documents"].priority == RecommendationPriority.LOW

        folder_recs = {
            r.affected_paths[0]: r
            for r in report.recommendations
            if r.category == RecommendationCategory.STORAGE_HEAVY_FOLDERS
        }
        # depth 0 root & below_sub excluded; media (HIGH) and raw_video (MEDIUM) keep overlap note
        assert root not in folder_recs
        assert below_sub not in folder_recs
        assert set(folder_recs) == {parent_dir, child_dir}
        assert folder_recs[parent_dir].priority == RecommendationPriority.HIGH
        assert folder_recs[child_dir].priority == RecommendationPriority.MEDIUM
        for f_rec in folder_recs.values():
            assert f_rec.estimated_recoverable_bytes is None
            assert f_rec.uncertainty_note and "not additive" in f_rec.uncertainty_note.lower()
            assert "ancestor or descendant" in f_rec.uncertainty_note.lower()

        zero_folder_cfg = RecommendationConfig(
            large_file_min_bytes=1_000_000,
            old_file_min_bytes=1_000_000,
            heavy_category_min_bytes=1_000_000,
            heavy_folder_min_bytes=1_000,
            heavy_folder_max_items=0,
        )
        zero_folder_report = StorageRecommendationEngine(db).recommend(
            sid,
            config=zero_folder_cfg,
            include_duplicates=False,
            reference_time=ts,
        )
        assert not any(
            r.category == RecommendationCategory.STORAGE_HEAVY_FOLDERS
            for r in zero_folder_report.recommendations
        )


def test_cancellation_behaviors_preserves_analytics_and_marks_incomplete(tmp_path: Path) -> None:
    """Pre-cancellation returns empty partial report; mid-run keeps analytics & partial dups."""
    root = (tmp_path / "cancel_rec").resolve()
    root.mkdir()
    dup_a = root / "a.bin"
    dup_b = root / "b.bin"
    big = root / "big.iso"
    dup_a.write_bytes(b"X" * 3_000)
    dup_b.write_bytes(b"X" * 3_000)
    big.write_bytes(b"Z" * 8_000)

    cfg = RecommendationConfig(
        large_file_min_bytes=5_000,
        old_file_min_bytes=1_000_000,
        heavy_category_min_bytes=1_000_000,
        heavy_folder_min_bytes=1_000_000,
        duplicate_medium_bytes=1_000,
        duplicate_high_bytes=10_000,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        engine = StorageRecommendationEngine(db)

        # 1. Cancelled before work begins
        pre_token = CancellationToken()
        pre_token.cancel()
        pre_report = engine.recommend(sid, config=cfg, cancellation_token=pre_token)
        assert pre_report.cancelled is True
        assert pre_report.duplicate_detection_complete is False
        assert pre_report.recommendations == ()
        assert "before analysis began" in pre_report.methodology_note.lower()

        # 2. Cancelled during duplicate detection after discovering one duplicate group
        now = datetime.now(tz=UTC)
        partial_group = DuplicateGroup(
            sha256="abc123" * 10 + "abcd",
            file_size_bytes=3_000,
            entries=(
                DuplicateFileEntry(1, dup_a.name, dup_a, now, 1, 10, 1, True),
                DuplicateFileEntry(2, dup_b.name, dup_b, now, 1, 11, 1, True),
            ),
            total_path_count=2,
            distinct_physical_copies=2,
            has_hard_links=False,
            has_unknown_physical_identity=False,
            estimated_duplicate_bytes=3_000,
        )
        partial_dup_report = DuplicateDetectionReport(
            scan_session_id=sid,
            root_path=root,
            cancelled=True,
            min_file_size_bytes=1,
            total_files_in_session=3,
            skipped_empty_files=0,
            size_candidate_files=2,
            partial_hashed_files=2,
            full_hashed_files=2,
            duplicate_groups=(partial_group,),
            hard_link_only_groups=(),
            total_duplicate_files=2,
            total_distinct_duplicate_copies=2,
            unknown_physical_identity_files=0,
            estimated_duplicate_bytes=3_000,
            errors=(
                DuplicateFileError(
                    99, root / "err.bin", "full_hashing", "PermissionError", "denied"
                ),
            ),
            duration_seconds=0.01,
            disclaimer="partial",
        )
        partial_rec = engine.recommend(
            sid,
            config=cfg,
            duplicate_report=partial_dup_report,
        )
        assert partial_rec.cancelled is True
        assert partial_rec.duplicate_detection_complete is False
        categories = {r.category for r in partial_rec.recommendations}
        assert RecommendationCategory.LARGE_FILES in categories
        assert RecommendationCategory.DUPLICATE_FILES in categories
        dup_rec = next(
            r
            for r in partial_rec.recommendations
            if r.category == RecommendationCategory.DUPLICATE_FILES
        )
        assert dup_rec.uncertainty_note and "cancelled" in dup_rec.uncertainty_note.lower()
        assert len(partial_rec.duplicate_detection_errors) == 1
        assert "cancelled before completion" in partial_rec.methodology_note.lower()
        assert "partial duplicate" in partial_rec.methodology_note.lower()


def test_empty_invalid_sessions_read_only_determinism_and_unicode(tmp_path: Path) -> None:
    """Covers empty scans, invalid sessions, read-only DB, determinism, and emoji paths."""
    empty_root = (tmp_path / "empty_dir").resolve()
    empty_root.mkdir()
    unicode_root = (tmp_path / "emoji_root").resolve()
    emoji_sub = unicode_root / "\U0001f4c2_media"
    emoji_sub.mkdir(parents=True)
    emoji_a = emoji_sub / "\U0001f680_alpha.bin"
    emoji_b = emoji_sub / "caf\u00e9_\U0001f9ea_beta.bin"
    emoji_a.write_bytes(b"EMOJI_DUP_" * 500)
    emoji_b.write_bytes(b"EMOJI_DUP_" * 500)

    cfg = RecommendationConfig(
        large_file_min_bytes=2_000,
        large_file_medium_bytes=4_000,
        large_file_high_bytes=6_000,
        old_file_min_bytes=1_000_000,
        duplicate_medium_bytes=2_000,
        duplicate_high_bytes=10_000,
        heavy_category_min_bytes=2_000,
        heavy_folder_min_bytes=2_000,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        empty_sid = ScanService(db).run_scan(empty_root).session.id
        running_sid = _persist_synthetic_session(db, empty_root, [], status="running")
        cancelled_sid = _persist_synthetic_session(db, empty_root, [], status="cancelled")
        failed_sid = _persist_synthetic_session(db, empty_root, [], status="failed")
        unicode_sid = ScanService(db).run_scan(unicode_root).session.id

        engine = StorageRecommendationEngine(db)

        # Empty scan
        empty_rep = engine.recommend(empty_sid)
        assert empty_rep.recommendations == ()
        assert empty_rep.cancelled is False
        assert empty_rep.duplicate_detection_complete is True

        # Invalid & incomplete session validation
        with pytest.raises(ValueError, match="positive integer"):
            engine.recommend(0)
        with pytest.raises(ValueError, match="positive integer"):
            engine.recommend(True)  # type: ignore[arg-type]
        with pytest.raises(SessionNotFoundError):
            engine.recommend(999999)
        for bad_sid in (running_sid, cancelled_sid, failed_sid):
            with pytest.raises(IncompleteSessionError, match="only 'completed' sessions"):
                engine.recommend(bad_sid)

        # Read-only guarantee + deterministic output + JSON serialization across repeated runs
        ref_time = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)
        rep1 = engine.recommend(unicode_sid, config=cfg, reference_time=ref_time)
        rep2 = engine.recommend(unicode_sid, config=cfg, reference_time=ref_time)
        assert json.dumps(rep1.to_dict(), sort_keys=True) == json.dumps(
            rep2.to_dict(), sort_keys=True
        )
        assert rep1.confirmed_duplicate_recoverable_bytes == 5_000
        assert any(emoji_a in r.affected_paths for r in rep1.recommendations)
        assert any(emoji_sub in r.affected_paths for r in rep1.recommendations)

        # Verify read_connection strictly rejects DB writes
        class _MutatingAnalytics(StorageAnalyticsEngine):
            def get_largest_files(self, scan_session_id: int, *, limit: int = 20) -> list[Any]:
                with self._db.read_connection() as conn:
                    conn.execute("DELETE FROM scan_sessions")
                return super().get_largest_files(scan_session_id, limit=limit)

        mutating_engine = StorageRecommendationEngine(
            db,
            analytics_engine=_MutatingAnalytics(db),
        )
        with pytest.raises(Exception) as exc_info:
            mutating_engine.recommend(unicode_sid, include_duplicates=False)
        assert (
            isinstance(exc_info.value, sqlite3.OperationalError)
            or "readonly" in str(exc_info.value).lower()
        )

    with pytest.raises(DatabaseClosedError):
        StorageRecommendationEngine(db).recommend(unicode_sid)


def test_recommendation_config_validation() -> None:
    """RecommendationConfig validates threshold ordering and rejects booleans/negatives."""
    with pytest.raises(ValueError, match="positive integer"):
        RecommendationConfig(large_file_min_bytes=0)
    with pytest.raises(ValueError, match="large_file_medium_bytes"):
        RecommendationConfig(large_file_min_bytes=100, large_file_medium_bytes=50)
    with pytest.raises(ValueError, match="Category shares"):
        RecommendationConfig(heavy_category_min_share=0.5, heavy_category_medium_share=0.2)
    with pytest.raises(ValueError, match=r"0\.0 and 1\.0"):
        RecommendationConfig(heavy_folder_high_share=1.5)
    with pytest.raises(ValueError, match="positive integer"):
        RecommendationConfig(old_file_min_age_days=True)  # type: ignore[arg-type]


def test_live_cancellation_empty_scan_variants_and_mismatched_duplicate_report(
    tmp_path: Path,
) -> None:
    """Covers live DuplicateDetector cancel, analytics cancel, empty variants, and ID mismatch."""
    empty_dir = (tmp_path / "empty_sub").resolve()
    empty_dir.mkdir()

    root = (tmp_path / "live_cancel").resolve()
    sub = root / "nested"
    sub.mkdir(parents=True)
    # Two duplicate size buckets so DuplicateDetector finishes larger bucket before cancellation
    big_a = root / "big_a.bin"
    big_b = sub / "big_b.bin"
    small_a = root / "small_a.bin"
    small_b = sub / "small_b.bin"
    big_a.write_bytes(b"BIG_BUCKET_" * 400)  # 4,400 B
    big_b.write_bytes(b"BIG_BUCKET_" * 400)
    small_a.write_bytes(b"SML_" * 500)  # 2,000 B
    small_b.write_bytes(b"SML_" * 500)

    cfg = RecommendationConfig(
        large_file_min_bytes=4_000,
        large_file_medium_bytes=4_200,
        large_file_high_bytes=10_000,
        old_file_min_bytes=1_000_000,
        duplicate_medium_bytes=2_000,
        duplicate_high_bytes=10_000,
        heavy_category_min_bytes=4_000,
        heavy_category_min_share=0.20,
        heavy_folder_min_bytes=4_000,
        heavy_folder_min_share=0.20,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        empty_sid = ScanService(db).run_scan(empty_dir).session.id
        sid = ScanService(db).run_scan(root).session.id

        # 1. Precomputed duplicate_report with mismatched session ID or invalid type
        other_dup_report = DuplicateDetector(db).detect(empty_sid)
        base_engine = StorageRecommendationEngine(db)
        with pytest.raises(ValueError, match="belongs to session"):
            base_engine.recommend(sid, duplicate_report=other_dup_report)
        with pytest.raises(TypeError, match="DuplicateDetectionReport"):
            base_engine.recommend(sid, duplicate_report="invalid")  # type: ignore[arg-type]

        # 2. Empty scan variants: include_duplicates=False and cancelled duplicate_report w/ errors
        empty_no_dup = base_engine.recommend(empty_sid, include_duplicates=False)
        assert empty_no_dup.cancelled is False
        assert empty_no_dup.duplicate_detection_complete is False
        assert empty_no_dup.duplicate_detection_errors == ()
        assert "disabled" in empty_no_dup.methodology_note.lower()

        empty_cancelled_dup = DuplicateDetectionReport(
            scan_session_id=empty_sid,
            root_path=empty_dir,
            cancelled=True,
            min_file_size_bytes=1,
            total_files_in_session=0,
            skipped_empty_files=0,
            size_candidate_files=0,
            partial_hashed_files=0,
            full_hashed_files=0,
            duplicate_groups=(),
            hard_link_only_groups=(),
            total_duplicate_files=0,
            total_distinct_duplicate_copies=0,
            unknown_physical_identity_files=0,
            estimated_duplicate_bytes=0,
            errors=(
                DuplicateFileError(1, empty_dir / "x", "validating", "OSError", "simulated error"),
            ),
            duration_seconds=0.0,
            disclaimer="partial",
        )
        empty_cancel_rep = base_engine.recommend(empty_sid, duplicate_report=empty_cancelled_dup)
        assert empty_cancel_rep.cancelled is True
        assert empty_cancel_rep.duplicate_detection_complete is False
        assert len(empty_cancel_rep.duplicate_detection_errors) == 1
        assert "cancelled" in empty_cancel_rep.methodology_note.lower()

        # 3. Live cancellation during DuplicateDetector.detect() after first bucket finishes
        live_token = CancellationToken()
        real_hasher = FileHasher()
        small_hashed = False

        class _CancelAfterFirstBucketHasher(FileHasher):
            def hash_full(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                res = real_hasher.hash_full(path, *args, **kwargs)
                nonlocal small_hashed
                # Cancel right after the larger bucket finishes, during the 2,000 B bucket
                if Path(path) in (small_a, small_b):
                    small_hashed = True
                    live_token.cancel()
                return res

        live_detector = DuplicateDetector(db, hasher=_CancelAfterFirstBucketHasher())
        live_engine = StorageRecommendationEngine(db, duplicate_detector=live_detector)
        live_rep = live_engine.recommend(sid, config=cfg, cancellation_token=live_token)

        assert small_hashed is True
        assert live_rep.cancelled is True
        assert live_rep.duplicate_detection_complete is False
        assert live_rep.confirmed_duplicate_recoverable_bytes == 4_400
        dup_recs = [
            r
            for r in live_rep.recommendations
            if r.category == RecommendationCategory.DUPLICATE_FILES
        ]
        # Big group confirmed before cancel; small group skipped on cancellation
        assert len(dup_recs) == 1
        assert set(dup_recs[0].affected_paths) == {big_a, big_b}
        assert dup_recs[0].uncertainty_note and "cancelled" in dup_recs[0].uncertainty_note.lower()
        assert any(
            r.category == RecommendationCategory.LARGE_FILES for r in live_rep.recommendations
        )

        # 4. Cancellation between analytics completion and DuplicateDetector.detect()
        between_token = CancellationToken()

        class _CancelAtFolderEndAnalytics(StorageAnalyticsEngine):
            def get_folder_stats(self, scan_session_id: int, **kwargs: Any) -> Any:
                res = super().get_folder_stats(scan_session_id, **kwargs)
                between_token.cancel()
                return res

        class _FailIfCalledDetector(DuplicateDetector):
            def detect(self, scan_session_id: int, **kwargs: Any) -> DuplicateDetectionReport:
                raise AssertionError("DuplicateDetector.detect should not run once cancelled.")

        between_engine = StorageRecommendationEngine(
            db,
            analytics_engine=_CancelAtFolderEndAnalytics(db),
            duplicate_detector=_FailIfCalledDetector(db),
        )
        between_rep = between_engine.recommend(sid, config=cfg, cancellation_token=between_token)
        assert between_rep.cancelled is True
        assert between_rep.duplicate_detection_complete is False
        assert any(
            r.category == RecommendationCategory.LARGE_FILES for r in between_rep.recommendations
        )
        assert not any(
            r.category == RecommendationCategory.DUPLICATE_FILES
            for r in between_rep.recommendations
        )

        # 5. Cancellation during analytics with include_duplicates=False (mid & final)
        mid_token = CancellationToken()

        class _MidAnalyticsCancel(StorageAnalyticsEngine):
            def get_largest_files(self, scan_session_id: int, **kwargs: Any) -> Any:
                res = super().get_largest_files(scan_session_id, **kwargs)
                mid_token.cancel()
                return res

            def get_category_stats(self, scan_session_id: int, **kwargs: Any) -> Any:
                raise AssertionError("Category stats must not run after earlier analytics cancel.")

        mid_engine = StorageRecommendationEngine(db, analytics_engine=_MidAnalyticsCancel(db))
        mid_rep = mid_engine.recommend(
            sid,
            config=cfg,
            include_duplicates=False,
            cancellation_token=mid_token,
        )
        assert mid_rep.cancelled is True
        assert mid_rep.duplicate_detection_complete is False
        assert "cancelled" in mid_rep.methodology_note.lower()

        end_token = CancellationToken()

        class _EndAnalyticsCancel(StorageAnalyticsEngine):
            def get_folder_stats(self, scan_session_id: int, **kwargs: Any) -> Any:
                res = super().get_folder_stats(scan_session_id, **kwargs)
                end_token.cancel()
                return res

        end_engine = StorageRecommendationEngine(db, analytics_engine=_EndAnalyticsCancel(db))
        end_rep = end_engine.recommend(
            sid,
            config=cfg,
            include_duplicates=False,
            cancellation_token=end_token,
        )
        assert end_rep.cancelled is True
        assert "cancelled" in end_rep.methodology_note.lower()

        # Uncancelled run with include_duplicates=False stays cancelled=False
        clean_no_dup = base_engine.recommend(sid, config=cfg, include_duplicates=False)
        assert clean_no_dup.cancelled is False
        assert clean_no_dup.duplicate_detection_complete is False
