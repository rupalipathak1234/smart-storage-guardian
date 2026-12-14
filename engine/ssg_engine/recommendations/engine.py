"""Deterministic, explainable, read-only Phase 6 Storage Recommendation Engine."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from ssg_engine.analytics.engine import StorageAnalyticsEngine
from ssg_engine.analytics.models import (
    CategoryStat,
    FolderStat,
    LargestFileEntry,
)
from ssg_engine.core.models import CancellationToken
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.db.models import require_non_empty_iso, utc_now
from ssg_engine.duplicates.detector import DuplicateDetector
from ssg_engine.duplicates.models import (
    DuplicateDetectionReport,
    DuplicateFileError,
    DuplicateGroup,
)
from ssg_engine.recommendations.models import (
    ConfidenceLevel,
    Recommendation,
    RecommendationCategory,
    RecommendationConfig,
    RecommendationEvidence,
    RecommendationPriority,
    RecommendationReport,
)
from ssg_engine.recommendations.queries import (
    OldFileCandidate,
    fetch_completed_session_summary,
    query_old_files,
)

_PRIORITY_RANK: Final[dict[RecommendationPriority, int]] = {
    RecommendationPriority.HIGH: 0,
    RecommendationPriority.MEDIUM: 1,
    RecommendationPriority.LOW: 2,
}


def _normalize_utc(value: datetime | None) -> datetime:
    if value is None:
        return utc_now()
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _is_cancelled(token: CancellationToken | None) -> bool:
    return token is not None and token.is_cancelled


def _format_bytes(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    value = float(size_bytes)
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024.0
        if value < 1024.0 or unit == "TiB":
            return f"{value:.2f} {unit}"
    return f"{size_bytes} B"


def _make_recommendation_id(
    scan_session_id: int,
    category: RecommendationCategory,
    target_key: str,
) -> str:
    payload = f"{scan_session_id}:{category.value}:{target_key}".encode()
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"rec-{category.value}-{digest}"


def _share(part_bytes: int, total_bytes: int) -> float | None:
    if total_bytes <= 0:
        return None
    return part_bytes / total_bytes


def _require_dependency(obj: object, name: str, methods: tuple[str, ...]) -> None:
    if obj is None:
        raise TypeError(f"{name} must not be None.")
    for method in methods:
        if not callable(getattr(obj, method, None)):
            raise TypeError(f"{name} must implement callable '{method}'.")


def _priority_for_large_file(
    size_bytes: int,
    share: float | None,
    config: RecommendationConfig,
) -> RecommendationPriority:
    if size_bytes >= config.large_file_high_bytes or (share is not None and share >= 0.20):
        return RecommendationPriority.HIGH
    if size_bytes >= config.large_file_medium_bytes or (share is not None and share >= 0.05):
        return RecommendationPriority.MEDIUM
    return RecommendationPriority.LOW


def _priority_for_old_file(
    size_bytes: int,
    age_days: float,
    share: float | None,
    config: RecommendationConfig,
) -> RecommendationPriority:
    is_very_old = age_days >= float(config.old_file_high_age_days)
    is_significant = size_bytes >= config.old_file_significant_bytes or (
        share is not None and share >= 0.05
    )
    if is_very_old and is_significant:
        return RecommendationPriority.HIGH
    if is_very_old or is_significant or (share is not None and share >= 0.02):
        return RecommendationPriority.MEDIUM
    return RecommendationPriority.LOW


def _priority_for_duplicate_group(
    group: DuplicateGroup,
    total_scanned_bytes: int,
    config: RecommendationConfig,
) -> RecommendationPriority:
    if group.has_unknown_physical_identity:
        # Priority reflects review importance of large candidate bytes even when
        # conservative recoverable bytes are None due to unverified physical IDs.
        upper_share = _share(group.file_size_bytes, total_scanned_bytes)
        if group.file_size_bytes >= config.duplicate_high_bytes or (
            upper_share is not None and upper_share >= 0.10
        ):
            return RecommendationPriority.HIGH
        if group.file_size_bytes >= config.duplicate_medium_bytes or (
            upper_share is not None and upper_share >= 0.02
        ):
            return RecommendationPriority.MEDIUM
        return RecommendationPriority.LOW

    recoverable = group.estimated_duplicate_bytes
    rec_share = _share(recoverable, total_scanned_bytes)
    if recoverable >= config.duplicate_high_bytes or (rec_share is not None and rec_share >= 0.10):
        return RecommendationPriority.HIGH
    if recoverable >= config.duplicate_medium_bytes or (
        rec_share is not None and rec_share >= 0.02
    ):
        return RecommendationPriority.MEDIUM
    return RecommendationPriority.LOW


def _priority_for_share(
    share: float,
    *,
    medium_share: float,
    high_share: float,
) -> RecommendationPriority:
    if share >= high_share:
        return RecommendationPriority.HIGH
    if share >= medium_share:
        return RecommendationPriority.MEDIUM
    return RecommendationPriority.LOW


def _build_large_file_recommendations(
    session_id: int,
    total_scanned_bytes: int,
    largest_files: list[LargestFileEntry],
    config: RecommendationConfig,
    generated_at: datetime,
) -> list[Recommendation]:
    items: list[Recommendation] = []
    for entry in largest_files:
        if entry.size_bytes < config.large_file_min_bytes:
            continue
        file_share = _share(entry.size_bytes, total_scanned_bytes)
        priority = _priority_for_large_file(entry.size_bytes, file_share, config)
        share_pct = f" ({file_share * 100:.1f}% of scanned storage)" if file_share else ""
        criteria = [
            f"size_bytes >= {config.large_file_min_bytes}",
            f"observed_size={entry.size_bytes}",
        ]
        if file_share is not None:
            criteria.append(f"share_of_scanned={file_share:.4f}")

        items.append(
            Recommendation(
                recommendation_id=_make_recommendation_id(
                    session_id,
                    RecommendationCategory.LARGE_FILES,
                    str(entry.path),
                ),
                category=RecommendationCategory.LARGE_FILES,
                priority=priority,
                title=f"Review large file: {entry.name} ({_format_bytes(entry.size_bytes)})",
                explanation=(
                    f"'{entry.path}' occupies {_format_bytes(entry.size_bytes)}{share_pct}, "
                    f"which exceeds the configured large-file threshold of "
                    f"{_format_bytes(config.large_file_min_bytes)}. "
                    f"Consider whether this file is still needed or can be archived elsewhere."
                ),
                evidence=RecommendationEvidence(
                    rule_name="large_file_size_threshold",
                    threshold_description=f"size_bytes >= {config.large_file_min_bytes}",
                    observed_bytes=entry.size_bytes,
                    total_scanned_bytes=total_scanned_bytes,
                    share_of_scanned_bytes=file_share,
                    item_count=1,
                    criteria_matched=tuple(criteria),
                ),
                affected_paths=(entry.path,),
                affected_groups=(),
                total_observed_bytes=entry.size_bytes,
                estimated_recoverable_bytes=None,
                confidence=ConfidenceLevel.HIGH,
                uncertainty_note=(
                    "File size alone does not indicate whether a file is unnecessary. "
                    "Recoverable storage is intentionally left unset (None) and depends on "
                    "user intent."
                ),
                generated_at=generated_at,
            )
        )
    return items


def _build_old_file_recommendations(
    session_id: int,
    total_scanned_bytes: int,
    old_files: list[OldFileCandidate],
    config: RecommendationConfig,
    generated_at: datetime,
) -> list[Recommendation]:
    items: list[Recommendation] = []
    for candidate in old_files:
        age_whole_days = int(candidate.age_days)
        file_share = _share(candidate.size_bytes, total_scanned_bytes)
        priority = _priority_for_old_file(
            candidate.size_bytes,
            candidate.age_days,
            file_share,
            config,
        )
        items.append(
            Recommendation(
                recommendation_id=_make_recommendation_id(
                    session_id,
                    RecommendationCategory.OLD_FILES,
                    str(candidate.path),
                ),
                category=RecommendationCategory.OLD_FILES,
                priority=priority,
                title=(
                    f"Review long-unmodified file ({age_whole_days}d): "
                    f"{candidate.name} ({_format_bytes(candidate.size_bytes)})"
                ),
                explanation=(
                    f"'{candidate.path}' ({_format_bytes(candidate.size_bytes)}) has an "
                    f"observed modification date of {candidate.modified_at.date().isoformat()} "
                    f"({age_whole_days} days before reference time), exceeding the "
                    f"{config.old_file_min_age_days}-day age threshold. Review whether this file "
                    f"is still needed; an older modification timestamp does not prove it is unused."
                ),
                evidence=RecommendationEvidence(
                    rule_name="old_file_modified_age_threshold",
                    threshold_description=(
                        f"age_days >= {config.old_file_min_age_days} AND "
                        f"size_bytes >= {config.old_file_min_bytes} (via observed_modified_at)"
                    ),
                    observed_bytes=candidate.size_bytes,
                    total_scanned_bytes=total_scanned_bytes,
                    share_of_scanned_bytes=file_share,
                    item_count=1,
                    criteria_matched=(
                        f"age_days={candidate.age_days:.2f}",
                        f"observed_modified_at={candidate.modified_at.isoformat()}",
                        f"size_bytes={candidate.size_bytes}",
                    ),
                ),
                affected_paths=(candidate.path,),
                affected_groups=(),
                total_observed_bytes=candidate.size_bytes,
                estimated_recoverable_bytes=None,
                confidence=ConfidenceLevel.MEDIUM,
                uncertainty_note=(
                    "Evaluated strictly from observed_modified_at (last_accessed timestamps are "
                    "not reliable proof of inactivity). Active reference data, backups, and media "
                    "archives commonly have old modification timestamps."
                ),
                generated_at=generated_at,
            )
        )
    return items


def _build_category_recommendations(
    session_id: int,
    total_scanned_bytes: int,
    category_stats: list[CategoryStat],
    config: RecommendationConfig,
    generated_at: datetime,
) -> list[Recommendation]:
    items: list[Recommendation] = []
    for stat in category_stats:
        if stat.total_size_bytes <= 0:
            continue
        if (
            stat.total_size_bytes < config.heavy_category_min_bytes
            or stat.share_of_bytes < config.heavy_category_min_share
        ):
            continue

        priority = _priority_for_share(
            stat.share_of_bytes,
            medium_share=config.heavy_category_medium_share,
            high_share=config.heavy_category_high_share,
        )
        items.append(
            Recommendation(
                recommendation_id=_make_recommendation_id(
                    session_id,
                    RecommendationCategory.STORAGE_HEAVY_CATEGORIES,
                    stat.category,
                ),
                category=RecommendationCategory.STORAGE_HEAVY_CATEGORIES,
                priority=priority,
                title=(
                    f"Review high-usage category '{stat.category}': "
                    f"{_format_bytes(stat.total_size_bytes)} ({stat.share_of_bytes * 100:.1f}%)"
                ),
                explanation=(
                    f"Category '{stat.category}' uses {_format_bytes(stat.total_size_bytes)} "
                    f"across {stat.file_count} files ({stat.share_of_bytes * 100:.1f}% of "
                    f"scanned storage). Review files in this category to understand major "
                    f"storage consumers."
                ),
                evidence=RecommendationEvidence(
                    rule_name="storage_heavy_category_threshold",
                    threshold_description=(
                        f"total_size_bytes >= {config.heavy_category_min_bytes} AND "
                        f"share_of_bytes >= {config.heavy_category_min_share:.2f}"
                    ),
                    observed_bytes=stat.total_size_bytes,
                    total_scanned_bytes=total_scanned_bytes,
                    share_of_scanned_bytes=stat.share_of_bytes,
                    item_count=stat.file_count,
                    criteria_matched=(
                        f"category={stat.category}",
                        f"file_count={stat.file_count}",
                        f"share_of_bytes={stat.share_of_bytes:.4f}",
                    ),
                ),
                affected_paths=(),
                affected_groups=(),
                total_observed_bytes=stat.total_size_bytes,
                estimated_recoverable_bytes=None,
                confidence=ConfidenceLevel.MEDIUM,
                uncertainty_note=(
                    "Category totals aggregate all files matching that extension class regardless "
                    "of importance; files within this category may also appear in individual file, "
                    "duplicate, or folder recommendations."
                ),
                generated_at=generated_at,
            )
        )
    return items


def _build_folder_recommendations(
    session_id: int,
    total_scanned_bytes: int,
    folders: tuple[FolderStat, ...],
    config: RecommendationConfig,
    generated_at: datetime,
) -> list[Recommendation]:
    if config.heavy_folder_max_items == 0:
        return []

    selected: list[tuple[FolderStat, float]] = []
    for folder in folders:
        # Exclude depth == 0 (scan root) because its recursive subtree trivially equals ~100%.
        if folder.depth < 1:
            continue
        folder_share = _share(folder.recursive_size_bytes, total_scanned_bytes)
        if folder_share is None:
            continue
        if (
            folder.recursive_size_bytes < config.heavy_folder_min_bytes
            or folder_share < config.heavy_folder_min_share
        ):
            continue
        selected.append((folder, folder_share))
        if len(selected) >= config.heavy_folder_max_items:
            break

    selected_paths = {folder.folder_path for folder, _ in selected}
    items: list[Recommendation] = []
    for folder, folder_share in selected:
        priority = _priority_for_share(
            folder_share,
            medium_share=config.heavy_folder_medium_share,
            high_share=config.heavy_folder_high_share,
        )

        has_nested_overlap = any(
            other != folder.folder_path
            and (
                folder.folder_path.is_relative_to(other) or other.is_relative_to(folder.folder_path)
            )
            for other in selected_paths
        )
        note_parts = [
            f"Subtree metrics include {folder.direct_file_count} direct files "
            f"({_format_bytes(folder.direct_size_bytes)}) plus descendant subfolders. "
            "Recursive folder sizes are not additive across ancestor/descendant folders."
        ]
        if has_nested_overlap:
            note_parts.append(
                "One or more ancestor or descendant folders are also flagged; do not add their "
                "recursive sizes together."
            )

        items.append(
            Recommendation(
                recommendation_id=_make_recommendation_id(
                    session_id,
                    RecommendationCategory.STORAGE_HEAVY_FOLDERS,
                    str(folder.folder_path),
                ),
                category=RecommendationCategory.STORAGE_HEAVY_FOLDERS,
                priority=priority,
                title=(
                    f"Review high-usage folder '{folder.folder_path.name}': "
                    f"{_format_bytes(folder.recursive_size_bytes)} ({folder_share * 100:.1f}%)"
                ),
                explanation=(
                    f"Folder '{folder.folder_path}' holds "
                    f"{_format_bytes(folder.recursive_size_bytes)} across "
                    f"{folder.recursive_file_count} recursive files ({folder_share * 100:.1f}% "
                    f"of scanned storage, including {_format_bytes(folder.direct_size_bytes)} in "
                    f"{folder.direct_file_count} direct files). Review contents in this subtree."
                ),
                evidence=RecommendationEvidence(
                    rule_name="storage_heavy_folder_threshold",
                    threshold_description=(
                        f"depth >= 1 AND recursive_size_bytes >= {config.heavy_folder_min_bytes} "
                        f"AND share >= {config.heavy_folder_min_share:.2f}"
                    ),
                    observed_bytes=folder.recursive_size_bytes,
                    total_scanned_bytes=total_scanned_bytes,
                    share_of_scanned_bytes=folder_share,
                    item_count=folder.recursive_file_count,
                    criteria_matched=(
                        f"depth={folder.depth}",
                        f"direct_files={folder.direct_file_count}",
                        f"direct_bytes={folder.direct_size_bytes}",
                        f"recursive_files={folder.recursive_file_count}",
                        f"recursive_bytes={folder.recursive_size_bytes}",
                    ),
                ),
                affected_paths=(folder.folder_path,),
                affected_groups=(),
                total_observed_bytes=folder.recursive_size_bytes,
                estimated_recoverable_bytes=None,
                confidence=ConfidenceLevel.MEDIUM,
                uncertainty_note=" ".join(note_parts),
                generated_at=generated_at,
            )
        )
    return items


def _build_duplicate_recommendations(
    session_id: int,
    total_scanned_bytes: int,
    dup_report: DuplicateDetectionReport,
    config: RecommendationConfig,
    generated_at: datetime,
) -> tuple[list[Recommendation], int, bool]:
    """Convert Phase 5 duplicate groups into conservative DUPLICATE_FILES recommendations."""
    confirmed_recoverable_total = sum(
        g.estimated_duplicate_bytes
        for g in dup_report.duplicate_groups
        if not g.has_unknown_physical_identity
    )
    has_uncertain = dup_report.unknown_physical_identity_files > 0 or any(
        g.has_unknown_physical_identity for g in dup_report.duplicate_groups
    )

    items: list[Recommendation] = []
    for group in dup_report.duplicate_groups[: config.duplicate_max_groups]:
        priority = _priority_for_duplicate_group(group, total_scanned_bytes, config)
        sample_name = group.entries[0].name if group.entries else group.sha256[:12]

        if group.has_unknown_physical_identity:
            recoverable_bytes: int | None = None
            confidence = ConfidenceLevel.LOW
            total_observed = group.file_size_bytes * group.total_path_count
            note_parts = [
                f"Physical file identity (st_dev, st_ino) could not be established for one or "
                f"more entries in this group ({group.total_path_count} paths observed). Hard "
                f"links cannot be distinguished from separate physical copies, so "
                f"estimated_recoverable_bytes is set to None rather than assuming recovery."
            ]
            rec_share: float | None = None
            explanation = (
                f"Found {group.total_path_count} paths matching '{sample_name}' "
                f"({_format_bytes(group.file_size_bytes)} each, SHA-256 {group.sha256[:12]}...). "
                f"Review whether multiple copies are needed; physical copy count could not be "
                f"verified reliably."
            )
        else:
            recoverable_bytes = group.estimated_duplicate_bytes
            confidence = ConfidenceLevel.HIGH
            total_observed = group.file_size_bytes * group.distinct_physical_copies
            rec_share = _share(recoverable_bytes, total_scanned_bytes)
            note_parts = [
                "Estimated recoverable bytes represent potential space freed if extra physical "
                "copies are removed while keeping one copy; not guaranteed recoverable."
            ]
            if group.has_hard_links:
                note_parts.append(
                    f"{group.total_path_count} paths collapse to "
                    f"{group.distinct_physical_copies} distinct physical copies via hard links."
                )
            explanation = (
                f"Found {group.distinct_physical_copies} verified physical copies across "
                f"{group.total_path_count} paths matching '{sample_name}' "
                f"({_format_bytes(group.file_size_bytes)} each, SHA-256 {group.sha256[:12]}...). "
                f"Review whether all copies are still needed; keeping one copy could potentially "
                f"recover up to {_format_bytes(recoverable_bytes)}."
            )

        if dup_report.cancelled:
            note_parts.append(
                "Duplicate detection was cancelled before completion; these results reflect only "
                "candidates verified before cancellation and may be incomplete."
            )

        items.append(
            Recommendation(
                recommendation_id=_make_recommendation_id(
                    session_id,
                    RecommendationCategory.DUPLICATE_FILES,
                    group.sha256,
                ),
                category=RecommendationCategory.DUPLICATE_FILES,
                priority=priority,
                title=(
                    f"Review duplicate files: '{sample_name}' "
                    f"({group.total_path_count} paths, {_format_bytes(group.file_size_bytes)} each)"
                ),
                explanation=explanation,
                evidence=RecommendationEvidence(
                    rule_name="verified_sha256_duplicate_group",
                    threshold_description=(
                        f"distinct_physical_copies >= 2 AND full SHA-256 match "
                        f"(min_file_size >= {dup_report.min_file_size_bytes})"
                    ),
                    observed_bytes=total_observed,
                    total_scanned_bytes=total_scanned_bytes,
                    share_of_scanned_bytes=rec_share,
                    item_count=group.total_path_count,
                    criteria_matched=(
                        f"sha256={group.sha256}",
                        f"file_size_bytes={group.file_size_bytes}",
                        f"total_path_count={group.total_path_count}",
                        f"distinct_physical_copies={group.distinct_physical_copies}",
                        f"has_unknown_physical_identity={group.has_unknown_physical_identity}",
                    ),
                ),
                affected_paths=tuple(entry.path for entry in group.entries),
                affected_groups=(group,),
                total_observed_bytes=total_observed,
                estimated_recoverable_bytes=recoverable_bytes,
                confidence=confidence,
                uncertainty_note=" ".join(note_parts),
                generated_at=generated_at,
            )
        )

    return items, confirmed_recoverable_total, has_uncertain


def _annotate_category_overlaps(
    recommendations: list[Recommendation],
) -> tuple[list[Recommendation], bool]:
    file_categories = frozenset(
        {
            RecommendationCategory.LARGE_FILES,
            RecommendationCategory.OLD_FILES,
            RecommendationCategory.DUPLICATE_FILES,
        }
    )
    cats_by_path: dict[Path, set[RecommendationCategory]] = defaultdict(set)
    for rec in recommendations:
        if rec.category in file_categories:
            for path in rec.affected_paths:
                cats_by_path[path].add(rec.category)

    overlaps_found = any(len(cats) > 1 for cats in cats_by_path.values())
    if not overlaps_found:
        return recommendations, False

    annotated: list[Recommendation] = []
    for rec in recommendations:
        if rec.category not in file_categories:
            annotated.append(rec)
            continue
        other_cats = sorted(
            {
                cat.value
                for path in rec.affected_paths
                for cat in cats_by_path[path]
                if cat != rec.category
            }
        )
        if not other_cats:
            annotated.append(rec)
            continue
        overlap_msg = (
            f"Overlap note: path(s) also appear in {', '.join(other_cats)}; "
            "do not sum observed bytes across recommendation categories."
        )
        merged_note = (
            f"{rec.uncertainty_note} {overlap_msg}" if rec.uncertainty_note else overlap_msg
        )
        annotated.append(replace(rec, uncertainty_note=merged_note))

    return annotated, True


class StorageRecommendationEngine:
    """Offline, strictly read-only Storage Recommendations Engine for Phase 6.

    Reuses Phase 4 ``StorageAnalyticsEngine`` and Phase 5 ``DuplicateDetector`` via
    ``DatabaseManager.read_connection()`` to produce deterministic, explainable,
    review-only recommendations.
    """

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        analytics_engine: StorageAnalyticsEngine | None = None,
        duplicate_detector: DuplicateDetector | None = None,
        default_config: RecommendationConfig | None = None,
    ) -> None:
        _require_dependency(db_manager, "db_manager", ("read_connection",))
        resolved_analytics = (
            analytics_engine if analytics_engine is not None else StorageAnalyticsEngine(db_manager)
        )
        resolved_duplicates = (
            duplicate_detector if duplicate_detector is not None else DuplicateDetector(db_manager)
        )
        _require_dependency(
            resolved_analytics,
            "analytics_engine",
            ("get_largest_files", "get_category_stats", "get_folder_stats", "get_age_analysis"),
        )
        _require_dependency(resolved_duplicates, "duplicate_detector", ("detect",))

        if default_config is not None and not isinstance(default_config, RecommendationConfig):
            raise TypeError("default_config must be a RecommendationConfig instance.")

        self._db = db_manager
        self._analytics = resolved_analytics
        self._duplicates = resolved_duplicates
        self._default_config = (
            default_config if default_config is not None else RecommendationConfig()
        )

    def recommend(
        self,
        scan_session_id: int,
        *,
        config: RecommendationConfig | None = None,
        include_duplicates: bool = True,
        duplicate_report: DuplicateDetectionReport | None = None,
        reference_time: datetime | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> RecommendationReport:
        """Generate explainable storage review recommendations for ``scan_session_id``."""
        cfg = config if config is not None else self._default_config
        if not isinstance(cfg, RecommendationConfig):
            raise TypeError("config must be a RecommendationConfig instance.")

        generated_at = _normalize_utc(reference_time)
        ref_iso = require_non_empty_iso(generated_at, "reference_time")

        with self._db.read_connection() as conn:
            summary = fetch_completed_session_summary(conn, scan_session_id)

        if duplicate_report is not None:
            if not isinstance(duplicate_report, DuplicateDetectionReport):
                raise TypeError("duplicate_report must be a DuplicateDetectionReport instance.")
            if duplicate_report.scan_session_id != summary.session_id:
                raise ValueError(
                    f"duplicate_report belongs to session {duplicate_report.scan_session_id}, "
                    f"expected {summary.session_id}."
                )

        if _is_cancelled(cancellation_token):
            return RecommendationReport(
                scan_session_id=summary.session_id,
                root_path=summary.root_path,
                generated_at=generated_at,
                cancelled=True,
                duplicate_detection_complete=False,
                total_scanned_files=summary.total_files,
                total_scanned_bytes=summary.total_size_bytes,
                recommendations=(),
                confirmed_duplicate_recoverable_bytes=0,
                has_uncertain_duplicate_estimates=False,
                missing_modified_timestamp_files=0,
                missing_modified_timestamp_bytes=0,
                duplicate_detection_errors=(),
                methodology_note=(
                    "Recommendation generation was cancelled before analysis began. "
                    "Analytics and duplicate detection did not complete."
                ),
            )

        if summary.total_files == 0:
            empty_cancelled = bool(
                include_duplicates and duplicate_report is not None and duplicate_report.cancelled
            )
            dup_complete = bool(include_duplicates and not empty_cancelled)
            empty_errors = (
                duplicate_report.errors
                if (include_duplicates and duplicate_report is not None)
                else ()
            )
            if empty_cancelled:
                empty_note = (
                    "Completed scan session contains 0 files; supplied duplicate detection "
                    "report was cancelled before completion and results must not be treated "
                    "as complete."
                )
            elif not include_duplicates:
                empty_note = (
                    "Completed scan session contains 0 files; no recommendations generated. "
                    "Duplicate detection was disabled (include_duplicates=False)."
                )
            else:
                empty_note = (
                    "Completed scan session contains 0 files; no recommendations generated."
                )

            return RecommendationReport(
                scan_session_id=summary.session_id,
                root_path=summary.root_path,
                generated_at=generated_at,
                cancelled=empty_cancelled,
                duplicate_detection_complete=dup_complete,
                total_scanned_files=0,
                total_scanned_bytes=0,
                recommendations=(),
                confirmed_duplicate_recoverable_bytes=0,
                has_uncertain_duplicate_estimates=False,
                missing_modified_timestamp_files=0,
                missing_modified_timestamp_bytes=0,
                duplicate_detection_errors=empty_errors,
                methodology_note=empty_note,
            )

        recommendations: list[Recommendation] = []
        cancelled = False
        missing_ts_files = 0
        missing_ts_bytes = 0

        age_report = self._analytics.get_age_analysis(
            summary.session_id, reference_time=generated_at
        )
        missing_ts_files = age_report.missing_timestamp_count
        missing_ts_bytes = age_report.missing_timestamp_size_bytes
        if _is_cancelled(cancellation_token):
            cancelled = True

        if not cancelled:
            largest_files = self._analytics.get_largest_files(
                summary.session_id,
                limit=cfg.large_file_max_items,
            )
            recommendations.extend(
                _build_large_file_recommendations(
                    summary.session_id,
                    summary.total_size_bytes,
                    largest_files,
                    cfg,
                    generated_at,
                )
            )
            if _is_cancelled(cancellation_token):
                cancelled = True

        if not cancelled:
            with self._db.read_connection() as conn:
                old_candidates = query_old_files(
                    conn,
                    summary.session_id,
                    reference_iso=ref_iso,
                    min_age_days=cfg.old_file_min_age_days,
                    min_size_bytes=cfg.old_file_min_bytes,
                    limit=cfg.old_file_max_items,
                )
            recommendations.extend(
                _build_old_file_recommendations(
                    summary.session_id,
                    summary.total_size_bytes,
                    old_candidates,
                    cfg,
                    generated_at,
                )
            )
            if _is_cancelled(cancellation_token):
                cancelled = True

        if not cancelled:
            category_stats = self._analytics.get_category_stats(summary.session_id)
            recommendations.extend(
                _build_category_recommendations(
                    summary.session_id,
                    summary.total_size_bytes,
                    category_stats,
                    cfg,
                    generated_at,
                )
            )
            if _is_cancelled(cancellation_token):
                cancelled = True

        if not cancelled:
            folder_report = self._analytics.get_folder_stats(
                summary.session_id,
                max_depth=cfg.heavy_folder_max_depth,
            )
            recommendations.extend(
                _build_folder_recommendations(
                    summary.session_id,
                    summary.total_size_bytes,
                    folder_report.folders,
                    cfg,
                    generated_at,
                )
            )
            if _is_cancelled(cancellation_token):
                cancelled = True

        dup_complete = False
        confirmed_dup_recoverable = 0
        has_uncertain_dups = False
        dup_errors: tuple[DuplicateFileError, ...] = ()

        if include_duplicates:
            resolved_dup_report: DuplicateDetectionReport | None = duplicate_report
            if resolved_dup_report is None and not cancelled:
                resolved_dup_report = self._duplicates.detect(
                    summary.session_id,
                    cancellation_token=cancellation_token,
                )

            if resolved_dup_report is not None:
                dup_errors = resolved_dup_report.errors
                if resolved_dup_report.cancelled:
                    cancelled = True
                    dup_complete = False
                else:
                    dup_complete = True

                dup_recs, confirmed_dup_recoverable, has_uncertain_dups = (
                    _build_duplicate_recommendations(
                        summary.session_id,
                        summary.total_size_bytes,
                        resolved_dup_report,
                        cfg,
                        generated_at,
                    )
                )
                recommendations.extend(dup_recs)

        if _is_cancelled(cancellation_token) and (not include_duplicates or not dup_complete):
            cancelled = True

        annotated_recs, overlaps_noted = _annotate_category_overlaps(recommendations)
        annotated_recs.sort(
            key=lambda r: (
                _PRIORITY_RANK[r.priority],
                -(
                    r.estimated_recoverable_bytes
                    if r.estimated_recoverable_bytes is not None
                    else r.total_observed_bytes
                ),
                r.category.value,
                r.recommendation_id,
            )
        )

        note_parts = [
            "Recommendations highlight storage usage for manual user review; priority indicates "
            "review importance and never implies deletion safety.",
            "Only verified duplicate groups with known physical identity report non-None "
            "estimated_recoverable_bytes; large, old, category, and folder rules report "
            "total_observed_bytes with estimated_recoverable_bytes=None.",
        ]
        if overlaps_noted:
            note_parts.append(
                "Some files appear in multiple categories; observed sizes are non-additive "
                "across rules."
            )
        if not include_duplicates:
            note_parts.append("Duplicate detection was disabled (include_duplicates=False).")
        if cancelled:
            note_parts.append(
                "Analysis was cancelled before completion; recommendations already generated "
                "from completed steps are preserved, and any partial duplicate results must not "
                "be treated as complete."
            )

        return RecommendationReport(
            scan_session_id=summary.session_id,
            root_path=summary.root_path,
            generated_at=generated_at,
            cancelled=cancelled,
            duplicate_detection_complete=dup_complete,
            total_scanned_files=summary.total_files,
            total_scanned_bytes=summary.total_size_bytes,
            recommendations=tuple(annotated_recs),
            confirmed_duplicate_recoverable_bytes=confirmed_dup_recoverable,
            has_uncertain_duplicate_estimates=has_uncertain_dups,
            missing_modified_timestamp_files=missing_ts_files,
            missing_modified_timestamp_bytes=missing_ts_bytes,
            duplicate_detection_errors=dup_errors,
            methodology_note=" ".join(note_parts),
        )
