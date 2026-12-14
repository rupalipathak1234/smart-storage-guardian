"""Read-only parameterized SQLite queries for Phase 4 Storage Analytics."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

from ssg_engine.analytics.models import (
    AmbiguousPathError,
    ChangedObservation,
    FileObservationSummary,
    LargestFileEntry,
    SessionNotFoundError,
)
from ssg_engine.db.models import iso_to_datetime


def supports_full_outer_join() -> bool:
    """Return ``True`` if the runtime SQLite library supports ``FULL OUTER JOIN`` (>= 3.39.0)."""
    return sqlite3.sqlite_version_info >= (3, 39, 0)


def supports_unixepoch_subsec() -> bool:
    """Return ``True`` if runtime SQLite supports ``unixepoch(..., 'subsec')`` (>= 3.42.0)."""
    return sqlite3.sqlite_version_info >= (3, 42, 0)


def validate_session_id(session_id: int, label: str = "scan_session_id") -> int:
    """Validate that a scan session ID is a positive integer (excluding booleans)."""
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError(f"{label} must be a positive integer.")
    return session_id


def fetch_session_header(conn: sqlite3.Connection, scan_session_id: int) -> tuple[int, Path]:
    """Verify ``scan_session_id`` exists and return ``(id, root_path)``."""
    valid_id = validate_session_id(scan_session_id)
    row = conn.execute(
        "SELECT id, root_path FROM scan_sessions WHERE id = ?",
        (valid_id,),
    ).fetchone()
    if row is None:
        raise SessionNotFoundError(f"Scan session not found: id={valid_id}")
    return int(row["id"]), Path(row["root_path"])


def query_extension_aggregates(
    conn: sqlite3.Connection,
    scan_session_id: int,
) -> list[tuple[str, int, int]]:
    """Aggregate ``(extension, file_count, total_size_bytes)`` directly in SQLite."""
    rows = conn.execute(
        """
        SELECT
            observed_extension AS extension,
            COUNT(*) AS file_count,
            COALESCE(SUM(observed_size_bytes), 0) AS total_size_bytes
        FROM scan_file_records
        WHERE scan_session_id = ?
        GROUP BY observed_extension
        ORDER BY total_size_bytes DESC, file_count DESC, extension ASC
        """,
        (scan_session_id,),
    ).fetchall()
    return [
        (str(row["extension"]), int(row["file_count"]), int(row["total_size_bytes"]))
        for row in rows
    ]


def query_largest_files(
    conn: sqlite3.Connection,
    scan_session_id: int,
    *,
    limit: int,
) -> list[LargestFileEntry]:
    """Fetch the largest ``limit`` observed files for ``scan_session_id``."""
    if limit == 0:
        return []

    rows = conn.execute(
        """
        SELECT
            file_id,
            observed_name,
            observed_path,
            observed_extension,
            observed_size_bytes,
            observed_modified_at
        FROM scan_file_records
        WHERE scan_session_id = ?
        ORDER BY observed_size_bytes DESC, observed_path ASC, id ASC
        LIMIT ?
        """,
        (scan_session_id, limit),
    ).fetchall()
    return [
        LargestFileEntry(
            file_id=int(row["file_id"]),
            name=str(row["observed_name"]),
            path=Path(row["observed_path"]),
            extension=str(row["observed_extension"]),
            size_bytes=int(row["observed_size_bytes"]),
            modified_at=iso_to_datetime(row["observed_modified_at"]),
        )
        for row in rows
    ]


def iter_session_folder_entries(
    conn: sqlite3.Connection,
    scan_session_id: int,
) -> Iterator[tuple[str, int]]:
    """Stream ``(observed_path, observed_size_bytes)`` rows without full-list materialization."""
    cursor = conn.execute(
        """
        SELECT observed_path, observed_size_bytes
        FROM scan_file_records
        WHERE scan_session_id = ?
        """,
        (scan_session_id,),
    )
    for row in cursor:
        yield str(row["observed_path"]), int(row["observed_size_bytes"])


def query_age_aggregates(
    conn: sqlite3.Connection,
    scan_session_id: int,
    *,
    reference_iso: str,
    thresholds_days: Sequence[int],
) -> dict[int, tuple[int, int]]:
    """Aggregate file counts and bytes per age bucket index in SQLite.

    Bucket ``-1`` captures rows where ``observed_modified_at`` is ``NULL`` or
    unparseable. Non-negative bucket indices ``0..len(thresholds_days)`` map to
    non-overlapping ``[min_days, max_days)`` ranges computed strictly from
    ``observed_modified_at`` (never ``observed_accessed_at``). Uses
    ``unixepoch(..., 'subsec')`` on SQLite >= 3.42.0 and falls back to
    ``julianday()`` on older SQLite versions.
    """
    use_subsec = supports_unixepoch_subsec()
    if use_subsec:
        age_expr = "(unixepoch(?1, 'subsec') - unixepoch(observed_modified_at, 'subsec'))"
        null_cond = (
            "observed_modified_at IS NULL OR unixepoch(observed_modified_at, 'subsec') IS NULL"
        )
    else:
        age_expr = "((julianday(?1) - julianday(observed_modified_at)) * 86400.0)"
        null_cond = "observed_modified_at IS NULL OR julianday(observed_modified_at) IS NULL"

    when_clauses: list[str] = []
    params: list[object] = [reference_iso]
    for idx, days in enumerate(thresholds_days):
        when_clauses.append(f"WHEN {age_expr} < ? THEN {idx}")
        params.append(float(days * 86400))

    last_idx = len(thresholds_days)
    case_sql = f"CASE WHEN {null_cond} THEN -1 " + " ".join(when_clauses) + f" ELSE {last_idx} END"
    params.append(scan_session_id)

    sql = f"""
        SELECT
            {case_sql} AS bucket_idx,
            COUNT(*) AS file_count,
            COALESCE(SUM(observed_size_bytes), 0) AS total_size_bytes
        FROM scan_file_records
        WHERE scan_session_id = ?
        GROUP BY bucket_idx
    """
    rows = conn.execute(sql, tuple(params)).fetchall()
    return {
        int(row["bucket_idx"]): (int(row["file_count"]), int(row["total_size_bytes"]))
        for row in rows
    }


def assert_no_duplicate_paths(conn: sqlite3.Connection, scan_session_id: int) -> None:
    """Raise ``AmbiguousPathError`` if ``scan_session_id`` has duplicate ``observed_path`` rows."""
    rows = conn.execute(
        """
        SELECT observed_path, COUNT(*) AS path_count
        FROM scan_file_records
        WHERE scan_session_id = ?
        GROUP BY observed_path
        HAVING COUNT(*) > 1
        ORDER BY observed_path ASC
        LIMIT 5
        """,
        (scan_session_id,),
    ).fetchall()
    if rows:
        samples = ", ".join(f"{row['observed_path']!r} (x{row['path_count']})" for row in rows)
        raise AmbiguousPathError(
            f"Scan session {scan_session_id} contains duplicate observed_path entries "
            f"and cannot be compared unambiguously by path: {samples}"
        )


def _build_diff_cte(*, use_full_outer_join: bool) -> str:
    if use_full_outer_join:
        join_body = """
            SELECT
                CASE
                    WHEN b.id IS NULL THEN 'added'
                    WHEN t.id IS NULL THEN 'removed'
                    WHEN b.observed_size_bytes != t.observed_size_bytes
                      OR b.observed_modified_at IS NOT t.observed_modified_at THEN 'changed'
                    ELSE 'unchanged'
                END AS diff_type,
                COALESCE(t.observed_path, b.observed_path) AS path,
                b.file_id AS b_file_id,
                b.observed_name AS b_name,
                b.observed_extension AS b_ext,
                b.observed_size_bytes AS b_size,
                b.observed_modified_at AS b_mtime,
                t.file_id AS t_file_id,
                t.observed_name AS t_name,
                t.observed_extension AS t_ext,
                t.observed_size_bytes AS t_size,
                t.observed_modified_at AS t_mtime
            FROM baseline_obs b
            FULL OUTER JOIN target_obs t
              ON b.observed_path = t.observed_path
        """
    else:
        join_body = """
            SELECT
                CASE
                    WHEN t.id IS NULL THEN 'removed'
                    WHEN b.observed_size_bytes != t.observed_size_bytes
                      OR b.observed_modified_at IS NOT t.observed_modified_at THEN 'changed'
                    ELSE 'unchanged'
                END AS diff_type,
                b.observed_path AS path,
                b.file_id AS b_file_id,
                b.observed_name AS b_name,
                b.observed_extension AS b_ext,
                b.observed_size_bytes AS b_size,
                b.observed_modified_at AS b_mtime,
                t.file_id AS t_file_id,
                t.observed_name AS t_name,
                t.observed_extension AS t_ext,
                t.observed_size_bytes AS t_size,
                t.observed_modified_at AS t_mtime
            FROM baseline_obs b
            LEFT JOIN target_obs t
              ON b.observed_path = t.observed_path
            UNION ALL
            SELECT
                'added' AS diff_type,
                t.observed_path AS path,
                NULL AS b_file_id,
                NULL AS b_name,
                NULL AS b_ext,
                NULL AS b_size,
                NULL AS b_mtime,
                t.file_id AS t_file_id,
                t.observed_name AS t_name,
                t.observed_extension AS t_ext,
                t.observed_size_bytes AS t_size,
                t.observed_modified_at AS t_mtime
            FROM target_obs t
            LEFT JOIN baseline_obs b
              ON t.observed_path = b.observed_path
            WHERE b.id IS NULL
        """

    return f"""
        WITH baseline_obs AS (
            SELECT * FROM scan_file_records WHERE scan_session_id = ?1
        ),
        target_obs AS (
            SELECT * FROM scan_file_records WHERE scan_session_id = ?2
        ),
        diff_rows AS (
            {join_body}
        )
    """


def query_session_diff(
    conn: sqlite3.Connection,
    baseline_session_id: int,
    target_session_id: int,
    *,
    detail_limit: int | None = None,
) -> tuple[
    dict[str, tuple[int, int, int]],
    list[FileObservationSummary],
    list[FileObservationSummary],
    list[ChangedObservation],
]:
    """Compute summary diff metrics and diff detail items between two validated sessions."""
    cte_sql = _build_diff_cte(use_full_outer_join=supports_full_outer_join())

    summary_rows = conn.execute(
        f"""
        {cte_sql}
        SELECT
            diff_type,
            COUNT(*) AS item_count,
            COALESCE(SUM(b_size), 0) AS total_b_size,
            COALESCE(SUM(t_size), 0) AS total_t_size
        FROM diff_rows
        GROUP BY diff_type
        """,
        (baseline_session_id, target_session_id),
    ).fetchall()

    summary: dict[str, tuple[int, int, int]] = {
        str(row["diff_type"]): (
            int(row["item_count"]),
            int(row["total_b_size"]),
            int(row["total_t_size"]),
        )
        for row in summary_rows
    }

    added: list[FileObservationSummary] = []
    removed: list[FileObservationSummary] = []
    changed: list[ChangedObservation] = []

    if detail_limit == 0:
        return summary, added, removed, changed

    if detail_limit is None:
        detail_rows = conn.execute(
            f"""
            {cte_sql}
            SELECT *
            FROM diff_rows
            WHERE diff_type != 'unchanged'
            ORDER BY diff_type ASC, path ASC
            """,
            (baseline_session_id, target_session_id),
        ).fetchall()
    else:
        detail_rows = conn.execute(
            f"""
            {cte_sql}
            SELECT *
            FROM diff_rows
            WHERE diff_type != 'unchanged'
            ORDER BY diff_type ASC, path ASC
            LIMIT ?3
            """,
            (baseline_session_id, target_session_id, detail_limit),
        ).fetchall()

    for row in detail_rows:
        kind = str(row["diff_type"])
        path = Path(row["path"])
        if kind == "added":
            added.append(
                FileObservationSummary(
                    file_id=int(row["t_file_id"]),
                    name=str(row["t_name"]),
                    path=path,
                    extension=str(row["t_ext"]),
                    size_bytes=int(row["t_size"]),
                    modified_at=iso_to_datetime(row["t_mtime"]),
                )
            )
        elif kind == "removed":
            removed.append(
                FileObservationSummary(
                    file_id=int(row["b_file_id"]),
                    name=str(row["b_name"]),
                    path=path,
                    extension=str(row["b_ext"]),
                    size_bytes=int(row["b_size"]),
                    modified_at=iso_to_datetime(row["b_mtime"]),
                )
            )
        elif kind == "changed":
            b_size = int(row["b_size"])
            t_size = int(row["t_size"])
            changed.append(
                ChangedObservation(
                    path=path,
                    baseline_file_id=int(row["b_file_id"]),
                    target_file_id=int(row["t_file_id"]),
                    baseline_size_bytes=b_size,
                    target_size_bytes=t_size,
                    size_delta_bytes=t_size - b_size,
                    baseline_modified_at=iso_to_datetime(row["b_mtime"]),
                    target_modified_at=iso_to_datetime(row["t_mtime"]),
                )
            )

    return summary, added, removed, changed
