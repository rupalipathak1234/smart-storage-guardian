"""Offline read-only Storage Analytics Engine backed by SQLite scan data."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from ssg_engine.analytics.categories import STORAGE_CATEGORIES, CategoryMapper
from ssg_engine.analytics.models import (
    AgeAnalysisReport,
    AgeBucket,
    CategoryStat,
    ExtensionStat,
    FolderStat,
    FolderStorageReport,
    LargestFileEntry,
    SessionComparisonReport,
)
from ssg_engine.analytics.queries import (
    assert_no_duplicate_paths,
    fetch_session_header,
    iter_session_folder_entries,
    query_age_aggregates,
    query_extension_aggregates,
    query_largest_files,
    query_session_diff,
)
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import require_non_empty_iso, utc_now

DEFAULT_AGE_THRESHOLDS_DAYS: Final[tuple[int, ...]] = (30, 90, 180, 365)

_COMPARISON_LIMITATIONS_NOTE: Final[str] = (
    "Historical comparison matches observations by observed_path and provisional "
    "(size_bytes, modified_at) attributes rather than permanent file IDs or content "
    "hashes. Renamed or moved files appear as removed + added, and in-place overwrites "
    "with identical size and modified_at appear unchanged."
)


def _validate_non_negative_int(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer.")
    return value


def _validate_thresholds(thresholds_days: Sequence[int]) -> tuple[int, ...]:
    if not thresholds_days:
        raise ValueError("thresholds_days must contain at least one positive day threshold.")
    cleaned: list[int] = []
    previous = 0
    for item in thresholds_days:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValueError("All age thresholds must be positive integers.")
        if item <= previous:
            raise ValueError("thresholds_days must be strictly increasing.")
        cleaned.append(item)
        previous = item
    return tuple(cleaned)


def _normalize_utc(value: datetime | None) -> datetime:
    if value is None:
        return utc_now()
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class StorageAnalyticsEngine:
    """Read-only analytics service operating on persisted SQLite scan snapshots.

    All methods read strictly through ``DatabaseManager.read_connection()`` and are
    completely decoupled from ``FileScanner`` and ``ScanService``.
    """

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        category_mapper: CategoryMapper | None = None,
    ) -> None:
        if db_manager is None or not callable(getattr(db_manager, "read_connection", None)):
            raise TypeError("db_manager must expose a callable 'read_connection'.")
        self._db = db_manager
        self._category_mapper = category_mapper if category_mapper is not None else CategoryMapper()

    def get_extension_stats(self, scan_session_id: int) -> list[ExtensionStat]:
        """Group files by normalized extension for ``scan_session_id``."""
        with self._db.read_connection() as conn:
            fetch_session_header(conn, scan_session_id)
            raw_rows = query_extension_aggregates(conn, scan_session_id)

        total_bytes = sum(size for _, _, size in raw_rows)
        return [
            ExtensionStat(
                extension=ext,
                file_count=count,
                total_size_bytes=size,
                share_of_bytes=(size / total_bytes) if total_bytes > 0 else 0.0,
            )
            for ext, count, size in raw_rows
        ]

    def get_largest_files(
        self,
        scan_session_id: int,
        *,
        limit: int = 20,
    ) -> list[LargestFileEntry]:
        """Return the largest ``limit`` files observed in ``scan_session_id``."""
        valid_limit = _validate_non_negative_int(limit, "limit")
        with self._db.read_connection() as conn:
            fetch_session_header(conn, scan_session_id)
            return query_largest_files(conn, scan_session_id, limit=valid_limit)

    def get_folder_stats(
        self,
        scan_session_id: int,
        *,
        max_depth: int | None = None,
        limit: int | None = None,
    ) -> FolderStorageReport:
        """Compute direct and recursive folder storage metrics without double counting.

        ``direct_file_count`` and ``direct_size_bytes`` count only files whose immediate
        parent is that folder, so summing direct metrics across all folders equals
        ``total_files`` and ``total_size_bytes``. ``recursive_*`` metrics include all
        descendant folders for tree inspection and must not be summed across levels.
        """
        if max_depth is not None:
            _validate_non_negative_int(max_depth, "max_depth")
        if limit is not None:
            _validate_non_negative_int(limit, "limit")

        direct_counts: dict[Path, int] = defaultdict(int)
        direct_sizes: dict[Path, int] = defaultdict(int)
        recursive_counts: dict[Path, int] = defaultdict(int)
        recursive_sizes: dict[Path, int] = defaultdict(int)

        total_files = 0
        total_size_bytes = 0

        with self._db.read_connection() as conn:
            _, root_path = fetch_session_header(conn, scan_session_id)
            for raw_path, size_bytes in iter_session_folder_entries(conn, scan_session_id):
                total_files += 1
                total_size_bytes += size_bytes

                immediate_folder = Path(raw_path).parent
                direct_counts[immediate_folder] += 1
                direct_sizes[immediate_folder] += size_bytes

                current = immediate_folder
                while True:
                    recursive_counts[current] += 1
                    recursive_sizes[current] += size_bytes
                    if current == root_path:
                        break
                    parent = current.parent
                    if parent == current:
                        break
                    # Stop climbing if observed_path is outside root_path
                    if not current.is_relative_to(root_path):
                        break
                    current = parent

        folder_items: list[FolderStat] = []
        for folder_path, rec_size in recursive_sizes.items():
            if folder_path == root_path:
                depth = 0
                parent_path: Path | None = None
            elif folder_path.is_relative_to(root_path):
                depth = len(folder_path.relative_to(root_path).parts)
                parent_path = folder_path.parent
            else:
                depth = 0
                parent_path = None

            if max_depth is not None and depth > max_depth:
                continue

            folder_items.append(
                FolderStat(
                    folder_path=folder_path,
                    parent_path=parent_path,
                    depth=depth,
                    direct_file_count=direct_counts[folder_path],
                    direct_size_bytes=direct_sizes[folder_path],
                    recursive_file_count=recursive_counts[folder_path],
                    recursive_size_bytes=rec_size,
                )
            )

        folder_items.sort(
            key=lambda item: (-item.recursive_size_bytes, item.depth, str(item.folder_path))
        )
        if limit is not None:
            folder_items = folder_items[:limit]

        return FolderStorageReport(
            scan_session_id=scan_session_id,
            root_path=root_path,
            total_files=total_files,
            total_size_bytes=total_size_bytes,
            folders=tuple(folder_items),
        )

    def get_age_analysis(
        self,
        scan_session_id: int,
        *,
        thresholds_days: Sequence[int] = DEFAULT_AGE_THRESHOLDS_DAYS,
        reference_time: datetime | None = None,
    ) -> AgeAnalysisReport:
        """Group files into non-overlapping age buckets using ``observed_modified_at`` only."""
        valid_thresholds = _validate_thresholds(thresholds_days)
        ref_dt = _normalize_utc(reference_time)
        ref_iso = require_non_empty_iso(ref_dt, "reference_time")

        with self._db.read_connection() as conn:
            fetch_session_header(conn, scan_session_id)
            grouped = query_age_aggregates(
                conn,
                scan_session_id,
                reference_iso=ref_iso,
                thresholds_days=valid_thresholds,
            )

        buckets: list[AgeBucket] = []
        lower = 0
        for idx, upper in enumerate(valid_thresholds):
            count, size = grouped.get(idx, (0, 0))
            buckets.append(
                AgeBucket(
                    label=f"{lower}-<{upper}d",
                    min_age_days=lower,
                    max_age_days=upper,
                    file_count=count,
                    total_size_bytes=size,
                )
            )
            lower = upper

        final_idx = len(valid_thresholds)
        final_count, final_size = grouped.get(final_idx, (0, 0))
        buckets.append(
            AgeBucket(
                label=f"{lower}d+",
                min_age_days=lower,
                max_age_days=None,
                file_count=final_count,
                total_size_bytes=final_size,
            )
        )

        missing_count, missing_size = grouped.get(-1, (0, 0))
        return AgeAnalysisReport(
            scan_session_id=scan_session_id,
            reference_time=ref_dt,
            buckets=tuple(buckets),
            missing_timestamp_count=missing_count,
            missing_timestamp_size_bytes=missing_size,
        )

    def get_category_stats(
        self,
        scan_session_id: int,
        *,
        category_mapper: CategoryMapper | None = None,
    ) -> list[CategoryStat]:
        """Aggregate file counts and bytes across configurable storage categories."""
        mapper = category_mapper if category_mapper is not None else self._category_mapper
        with self._db.read_connection() as conn:
            fetch_session_header(conn, scan_session_id)
            ext_rows = query_extension_aggregates(conn, scan_session_id)

        counts: dict[str, int] = dict.fromkeys(STORAGE_CATEGORIES, 0)
        sizes: dict[str, int] = dict.fromkeys(STORAGE_CATEGORIES, 0)

        for ext, count, size in ext_rows:
            category = mapper.classify(ext)
            counts[category] += count
            sizes[category] += size

        total_bytes = sum(sizes.values())
        category_order = {name: idx for idx, name in enumerate(STORAGE_CATEGORIES)}
        stats = [
            CategoryStat(
                category=category,
                file_count=counts[category],
                total_size_bytes=sizes[category],
                share_of_bytes=(sizes[category] / total_bytes) if total_bytes > 0 else 0.0,
            )
            for category in STORAGE_CATEGORIES
        ]
        stats.sort(key=lambda item: (-item.total_size_bytes, category_order[item.category]))
        return stats

    def compare_sessions(
        self,
        baseline_session_id: int,
        target_session_id: int,
        *,
        detail_limit: int | None = None,
    ) -> SessionComparisonReport:
        """Compare two persisted scan sessions by ``observed_path``.

        Raises ``AmbiguousPathError`` if either session contains duplicate
        ``observed_path`` rows, preventing silent merges or join multiplication.
        """
        if detail_limit is not None:
            _validate_non_negative_int(detail_limit, "detail_limit")

        with self._db.read_connection() as conn:
            baseline_id, baseline_root = fetch_session_header(conn, baseline_session_id)
            target_id, target_root = fetch_session_header(conn, target_session_id)

            assert_no_duplicate_paths(conn, baseline_id)
            if target_id != baseline_id:
                assert_no_duplicate_paths(conn, target_id)

            summary, added, removed, changed = query_session_diff(
                conn,
                baseline_id,
                target_id,
                detail_limit=detail_limit,
            )

        added_count, _, total_added_bytes = summary.get("added", (0, 0, 0))
        removed_count, total_removed_bytes, _ = summary.get("removed", (0, 0, 0))
        changed_count, changed_b_bytes, changed_t_bytes = summary.get("changed", (0, 0, 0))
        unchanged_count, unchanged_size_bytes, _ = summary.get("unchanged", (0, 0, 0))

        net_delta = (total_added_bytes + changed_t_bytes) - (total_removed_bytes + changed_b_bytes)

        return SessionComparisonReport(
            baseline_session_id=baseline_id,
            target_session_id=target_id,
            baseline_root_path=baseline_root,
            target_root_path=target_root,
            same_root=baseline_root == target_root,
            added_count=added_count,
            removed_count=removed_count,
            changed_count=changed_count,
            unchanged_count=unchanged_count,
            total_added_bytes=total_added_bytes,
            total_removed_bytes=total_removed_bytes,
            unchanged_size_bytes=unchanged_size_bytes,
            net_size_delta_bytes=net_delta,
            added=tuple(added),
            removed=tuple(removed),
            changed=tuple(changed),
            limitations_note=_COMPARISON_LIMITATIONS_NOTE,
        )
