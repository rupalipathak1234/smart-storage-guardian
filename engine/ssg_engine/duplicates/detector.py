"""Read-only duplicate file detection engine built on persisted scan snapshots."""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Final

from ssg_engine.core.models import CancellationToken
from ssg_engine.db.manager import DatabaseManager
from ssg_engine.duplicates.hasher import (
    FileHasher,
    FileHashResult,
    PhysicalIdentityChangedError,
)
from ssg_engine.duplicates.models import (
    DuplicateDetectionReport,
    DuplicateFileEntry,
    DuplicateFileError,
    DuplicateGroup,
    DuplicateProgress,
    DuplicateStage,
)
from ssg_engine.duplicates.queries import (
    CandidateFileRecord,
    fetch_completed_session,
    query_candidates_for_size,
    query_session_file_counts,
    query_size_candidate_buckets,
)

_BASE_DISCLAIMER: Final[str] = (
    "Estimated duplicate bytes are non-binding estimates, not guaranteed recoverable "
    "storage. Actual reclaimed disk space may differ due to sparse files, NTFS "
    "compression, filesystem deduplication, concurrent changes, or retention choices."
)

_UNKNOWN_IDENTITY_DISCLAIMER: Final[str] = (
    " Physical file identity (st_dev, st_ino) could not be established for {count} "
    "file(s); hard-linked aliases cannot be ruled out, so storage estimates carry "
    "additional uncertainty."
)


def _emit_progress(
    callback: Callable[[DuplicateProgress], None] | None,
    *,
    stage: DuplicateStage,
    processed_files: int,
    total_candidate_files: int,
    bytes_hashed: int,
    current_path: Path | None,
) -> None:
    if callback is None:
        return
    callback(
        DuplicateProgress(
            stage=stage,
            processed_files=processed_files,
            total_candidate_files=total_candidate_files,
            bytes_hashed=bytes_hashed,
            current_path=current_path,
        )
    )


def _is_cancelled(token: CancellationToken | None) -> bool:
    return token is not None and token.is_cancelled


def _build_group(
    sha256: str,
    size_bytes: int,
    items: list[tuple[CandidateFileRecord, FileHashResult]],
) -> DuplicateGroup:
    entries: list[DuplicateFileEntry] = []
    physical_keys: set[tuple[object, ...]] = set()
    has_unknown_identity = False

    for idx, (candidate, hash_res) in enumerate(items):
        if not hash_res.physical_identity_known:
            has_unknown_identity = True

        if (
            hash_res.physical_identity_known
            and hash_res.nlink > 1
            and hash_res.device_id is not None
            and hash_res.inode is not None
        ):
            physical_keys.add(("id", hash_res.device_id, hash_res.inode))
        else:
            # Never merge paths when nlink <= 1 or physical identity is unknown
            physical_keys.add(("path", idx))

        entries.append(
            DuplicateFileEntry(
                file_id=candidate.file_id,
                name=candidate.name,
                path=candidate.path,
                modified_at=hash_res.modified_at,
                device_id=hash_res.device_id,
                inode=hash_res.inode,
                nlink=hash_res.nlink,
                physical_identity_known=hash_res.physical_identity_known,
            )
        )

    entries.sort(key=lambda e: str(e.path))
    distinct_copies = len(physical_keys)
    total_paths = len(entries)
    return DuplicateGroup(
        sha256=sha256,
        file_size_bytes=size_bytes,
        entries=tuple(entries),
        total_path_count=total_paths,
        distinct_physical_copies=distinct_copies,
        has_hard_links=total_paths > distinct_copies,
        has_unknown_physical_identity=has_unknown_identity,
        estimated_duplicate_bytes=size_bytes * max(0, distinct_copies - 1),
    )


class DuplicateDetector:
    """Read-only duplicate file detector operating on completed scan snapshots."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        *,
        hasher: FileHasher | None = None,
        min_file_size_bytes: int = 1,
    ) -> None:
        if db_manager is None or not callable(getattr(db_manager, "read_connection", None)):
            raise TypeError("db_manager must expose a callable 'read_connection'.")
        if (
            isinstance(min_file_size_bytes, bool)
            or not isinstance(min_file_size_bytes, int)
            or min_file_size_bytes < 0
        ):
            raise ValueError("min_file_size_bytes must be a non-negative integer.")

        resolved_hasher = hasher if hasher is not None else FileHasher()
        if (
            not callable(getattr(resolved_hasher, "hash_partial", None))
            or not callable(getattr(resolved_hasher, "hash_full", None))
            or not callable(getattr(resolved_hasher, "verify_metadata", None))
        ):
            raise TypeError(
                "hasher must implement 'hash_partial', 'hash_full', and 'verify_metadata'."
            )

        self._db = db_manager
        self._hasher = resolved_hasher
        self._min_file_size_bytes = min_file_size_bytes

    @property
    def min_file_size_bytes(self) -> int:
        """Return the minimum file size threshold eligible for duplicate detection."""
        return self._min_file_size_bytes

    def detect(
        self,
        scan_session_id: int,
        *,
        cancellation_token: CancellationToken | None = None,
        progress_callback: Callable[[DuplicateProgress], None] | None = None,
    ) -> DuplicateDetectionReport:
        """Detect exact duplicate files for a completed ``scan_session_id``."""
        started = time.perf_counter()

        with self._db.read_connection() as conn:
            session_id, root_path = fetch_completed_session(conn, scan_session_id)
            total_files_in_session, empty_file_count = query_session_file_counts(conn, session_id)
            size_buckets = query_size_candidate_buckets(
                conn,
                session_id,
                min_file_size_bytes=self._min_file_size_bytes,
            )

        skipped_empty_files = empty_file_count if self._min_file_size_bytes >= 1 else 0
        size_candidate_files = sum(cnt for _, cnt in size_buckets)

        _emit_progress(
            progress_callback,
            stage="querying_candidates",
            processed_files=0,
            total_candidate_files=size_candidate_files,
            bytes_hashed=0,
            current_path=None,
        )

        partial_hashed_files = 0
        full_hashed_files = 0
        bytes_hashed = 0
        processed_files = 0
        cancelled = _is_cancelled(cancellation_token)

        duplicate_groups: list[DuplicateGroup] = []
        hard_link_only_groups: list[DuplicateGroup] = []
        errors: list[DuplicateFileError] = []

        if not cancelled:
            partial_threshold = 2 * self._hasher.partial_chunk_size

            for size_bytes, _ in size_buckets:
                if _is_cancelled(cancellation_token):
                    cancelled = True
                    break

                with self._db.read_connection() as conn:
                    candidates = query_candidates_for_size(
                        conn,
                        session_id,
                        size_bytes=size_bytes,
                    )

                valid_candidates: list[CandidateFileRecord] = []
                for candidate in candidates:
                    if candidate.modified_at is None:
                        errors.append(
                            DuplicateFileError(
                                file_id=candidate.file_id,
                                path=candidate.path,
                                stage="validating_snapshot",
                                error_type="MissingSnapshotTimestamp",
                                message="Snapshot modified_at is NULL; cannot validate file.",
                            )
                        )
                        processed_files += 1
                    else:
                        valid_candidates.append(candidate)

                if len(valid_candidates) < 2:
                    processed_files += len(valid_candidates)
                    continue

                if size_bytes <= partial_threshold:
                    # Single-pass full hashing for small files to avoid reading twice.
                    full_groups_input: list[tuple[CandidateFileRecord, FileHashResult | None]] = [
                        (c, None) for c in valid_candidates
                    ]
                else:
                    partial_buckets: dict[str, list[tuple[CandidateFileRecord, FileHashResult]]] = (
                        defaultdict(list)
                    )
                    for candidate in valid_candidates:
                        if _is_cancelled(cancellation_token):
                            cancelled = True
                            break

                        _emit_progress(
                            progress_callback,
                            stage="partial_hashing",
                            processed_files=processed_files,
                            total_candidate_files=size_candidate_files,
                            bytes_hashed=bytes_hashed,
                            current_path=candidate.path,
                        )
                        try:
                            partial_res = self._hasher.hash_partial(
                                candidate.path,
                                expected_size=candidate.size_bytes,
                                expected_modified_at=candidate.modified_at,
                                require_modified_at=True,
                                root_path=root_path,
                                cancellation_token=cancellation_token,
                            )
                        except (OSError, ValueError) as exc:
                            errors.append(
                                DuplicateFileError(
                                    file_id=candidate.file_id,
                                    path=candidate.path,
                                    stage="partial_hashing",
                                    error_type=type(exc).__name__,
                                    message=str(exc),
                                )
                            )
                            processed_files += 1
                            continue

                        if partial_res is None:
                            cancelled = True
                            break

                        partial_hashed_files += 1
                        bytes_hashed += partial_res.bytes_read
                        partial_buckets[partial_res.digest].append((candidate, partial_res))

                    if cancelled:
                        break

                    full_groups_input = []
                    for bucket_items in partial_buckets.values():
                        if len(bucket_items) >= 2:
                            full_groups_input.extend(bucket_items)
                        else:
                            processed_files += len(bucket_items)

                if not full_groups_input:
                    continue

                full_buckets: dict[str, list[tuple[CandidateFileRecord, FileHashResult]]] = (
                    defaultdict(list)
                )
                cached_by_phys: dict[tuple[int, int], FileHashResult] = {}

                for candidate, partial_res in full_groups_input:
                    if _is_cancelled(cancellation_token):
                        cancelled = True
                        break

                    if (
                        partial_res is not None
                        and partial_res.physical_identity_known
                        and partial_res.nlink > 1
                        and partial_res.device_id is not None
                        and partial_res.inode is not None
                        and (partial_res.device_id, partial_res.inode) in cached_by_phys
                    ):
                        phys_key = (partial_res.device_id, partial_res.inode)
                        _emit_progress(
                            progress_callback,
                            stage="full_hashing",
                            processed_files=processed_files,
                            total_candidate_files=size_candidate_files,
                            bytes_hashed=bytes_hashed,
                            current_path=candidate.path,
                        )
                        try:
                            alias_meta = self._hasher.verify_metadata(
                                candidate.path,
                                expected_size=candidate.size_bytes,
                                expected_modified_at=candidate.modified_at,
                                require_modified_at=True,
                                root_path=root_path,
                                cancellation_token=cancellation_token,
                            )
                        except (OSError, ValueError) as exc:
                            errors.append(
                                DuplicateFileError(
                                    file_id=candidate.file_id,
                                    path=candidate.path,
                                    stage="full_hashing",
                                    error_type=type(exc).__name__,
                                    message=str(exc),
                                )
                            )
                            processed_files += 1
                            continue

                        if alias_meta is None:
                            cancelled = True
                            break

                        if (
                            not alias_meta.physical_identity_known
                            or alias_meta.nlink <= 1
                            or (alias_meta.device_id, alias_meta.inode) != phys_key
                        ):
                            errors.append(
                                DuplicateFileError(
                                    file_id=candidate.file_id,
                                    path=candidate.path,
                                    stage="full_hashing",
                                    error_type=PhysicalIdentityChangedError.__name__,
                                    message=(
                                        f"Hard-link alias physical identity changed between "
                                        f"partial and full hashing for {candidate.path}."
                                    ),
                                )
                            )
                            processed_files += 1
                            continue

                        cached_full = cached_by_phys[phys_key]
                        reused_res = FileHashResult(
                            digest=cached_full.digest,
                            size_bytes=alias_meta.size_bytes,
                            modified_at=alias_meta.modified_at,
                            mtime_ns=alias_meta.mtime_ns,
                            device_id=alias_meta.device_id,
                            inode=alias_meta.inode,
                            nlink=alias_meta.nlink,
                            physical_identity_known=alias_meta.physical_identity_known,
                            bytes_read=0,
                        )
                        full_buckets[cached_full.digest].append((candidate, reused_res))
                        processed_files += 1
                        continue

                    _emit_progress(
                        progress_callback,
                        stage="full_hashing",
                        processed_files=processed_files,
                        total_candidate_files=size_candidate_files,
                        bytes_hashed=bytes_hashed,
                        current_path=candidate.path,
                    )
                    try:
                        full_res_opt = self._hasher.hash_full(
                            candidate.path,
                            expected_size=candidate.size_bytes,
                            expected_modified_at=candidate.modified_at,
                            require_modified_at=True,
                            root_path=root_path,
                            cancellation_token=cancellation_token,
                        )
                    except (OSError, ValueError) as exc:
                        errors.append(
                            DuplicateFileError(
                                file_id=candidate.file_id,
                                path=candidate.path,
                                stage="full_hashing",
                                error_type=type(exc).__name__,
                                message=str(exc),
                            )
                        )
                        processed_files += 1
                        continue

                    if full_res_opt is None:
                        cancelled = True
                        break

                    full_hashed_files += 1
                    bytes_hashed += full_res_opt.bytes_read
                    processed_files += 1
                    if (
                        full_res_opt.physical_identity_known
                        and full_res_opt.nlink > 1
                        and full_res_opt.device_id is not None
                        and full_res_opt.inode is not None
                    ):
                        cached_by_phys[(full_res_opt.device_id, full_res_opt.inode)] = full_res_opt
                    full_buckets[full_res_opt.digest].append((candidate, full_res_opt))

                if cancelled:
                    break

                _emit_progress(
                    progress_callback,
                    stage="grouping",
                    processed_files=processed_files,
                    total_candidate_files=size_candidate_files,
                    bytes_hashed=bytes_hashed,
                    current_path=None,
                )
                for sha256, group_items in full_buckets.items():
                    if len(group_items) < 2:
                        continue
                    group = _build_group(sha256, size_bytes, group_items)
                    if group.distinct_physical_copies >= 2:
                        duplicate_groups.append(group)
                    else:
                        hard_link_only_groups.append(group)

        duplicate_groups.sort(
            key=lambda g: (-g.estimated_duplicate_bytes, -g.file_size_bytes, g.sha256)
        )
        hard_link_only_groups.sort(key=lambda g: (-g.file_size_bytes, g.sha256))

        total_dup_files = sum(g.total_path_count for g in duplicate_groups)
        total_distinct_copies = sum(g.distinct_physical_copies for g in duplicate_groups)
        estimated_dup_bytes = sum(g.estimated_duplicate_bytes for g in duplicate_groups)
        unknown_identity_files = sum(
            1
            for group in (*duplicate_groups, *hard_link_only_groups)
            for entry in group.entries
            if not entry.physical_identity_known
        )

        disclaimer = _BASE_DISCLAIMER
        if unknown_identity_files > 0:
            disclaimer += _UNKNOWN_IDENTITY_DISCLAIMER.format(count=unknown_identity_files)

        return DuplicateDetectionReport(
            scan_session_id=session_id,
            root_path=root_path,
            cancelled=cancelled,
            min_file_size_bytes=self._min_file_size_bytes,
            total_files_in_session=total_files_in_session,
            skipped_empty_files=skipped_empty_files,
            size_candidate_files=size_candidate_files,
            partial_hashed_files=partial_hashed_files,
            full_hashed_files=full_hashed_files,
            duplicate_groups=tuple(duplicate_groups),
            hard_link_only_groups=tuple(hard_link_only_groups),
            total_duplicate_files=total_dup_files,
            total_distinct_duplicate_copies=total_distinct_copies,
            unknown_physical_identity_files=unknown_identity_files,
            estimated_duplicate_bytes=estimated_dup_bytes,
            errors=tuple(errors),
            duration_seconds=time.perf_counter() - started,
            disclaimer=disclaimer,
        )
