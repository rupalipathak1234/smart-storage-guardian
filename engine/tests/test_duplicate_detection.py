"""Comprehensive tests for Phase 5 Duplicate File Detection Engine."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ssg_engine import CancellationToken, FileEntry, ScanService
from ssg_engine.analytics import SessionNotFoundError
from ssg_engine.db import (
    DatabaseClosedError,
    DatabaseManager,
    FilesRepository,
    ScanFileRecordsRepository,
    ScanSessionsRepository,
)
from ssg_engine.duplicates import (
    DuplicateDetector,
    DuplicateProgress,
    FileHasher,
    FileHashResult,
    FileModifiedDuringHashError,
    IncompleteSessionError,
    PhysicalIdentityChangedError,
    SnapshotMismatchError,
    SymlinkOrReparsePointError,
    UnsafeFileError,
)
from ssg_engine.duplicates import hasher as hasher_mod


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


def _entry_from_disk(path: Path) -> FileEntry:
    st = path.stat()
    mtime = datetime.fromtimestamp(st.st_mtime, tz=UTC)
    return FileEntry(
        name=path.name,
        path=path.resolve(),
        extension=path.suffix.lower(),
        size_bytes=st.st_size,
        created_at=mtime,
        modified_at=mtime,
        accessed_at=mtime,
    )


def test_exact_duplicates_and_byte_calculations(tmp_path: Path) -> None:
    """Exact duplicates across nested directories are grouped with accurate byte estimates."""
    root = (tmp_path / "dup_root").resolve()
    sub = root / "sub"
    sub.mkdir(parents=True)

    (root / "a1.bin").write_bytes(b"duplicate-payload-A" * 20)  # 380 B
    (sub / "a2.bin").write_bytes(b"duplicate-payload-A" * 20)
    (sub / "a3.bin").write_bytes(b"duplicate-payload-A" * 20)
    (root / "b1.txt").write_bytes(b"duplicate-payload-B" * 10)  # 190 B
    (sub / "b2.txt").write_bytes(b"duplicate-payload-B" * 10)
    (root / "unique.txt").write_bytes(b"only-one-copy")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        scan_report = ScanService(db).run_scan(root)
        report = DuplicateDetector(db).detect(scan_report.session.id)

        assert report.cancelled is False
        assert report.total_files_in_session == 6
        assert report.size_candidate_files == 5
        assert len(report.duplicate_groups) == 2
        assert report.total_duplicate_files == 5
        assert report.total_distinct_duplicate_copies == 5
        assert report.estimated_duplicate_bytes == (380 * 2) + (190 * 1)
        assert report.errors == ()
        assert "not guaranteed recoverable" in report.disclaimer.lower()

        g0, g1 = report.duplicate_groups
        assert g0.estimated_duplicate_bytes == 760
        assert g0.sha256 == hashlib.sha256(b"duplicate-payload-A" * 20).hexdigest()
        assert g1.estimated_duplicate_bytes == 190

        payload = json.loads(json.dumps(report.to_dict()))
        assert payload["duplicate_group_count"] == 2
        assert payload["estimated_duplicate_bytes"] == 950

        # Original files untouched
        assert (root / "a1.bin").read_bytes() == b"duplicate-payload-A" * 20


def test_same_size_different_content_rejected(tmp_path: Path) -> None:
    """Files with identical size but different content produce zero duplicate groups."""
    root = (tmp_path / "same_size").resolve()
    root.mkdir()
    # Small files (<= 2 * partial_chunk_size)
    (root / "small_1.bin").write_bytes(b"AAAA1111")
    (root / "small_2.bin").write_bytes(b"BBBB2222")
    # Larger files (> 2 * partial_chunk_size with default 64 KiB -> > 128 KiB)
    (root / "big_1.bin").write_bytes(b"X" * 140_000)
    (root / "big_2.bin").write_bytes(b"Y" * 140_000)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        report = DuplicateDetector(db).detect(sid)

        assert report.duplicate_groups == ()
        assert report.estimated_duplicate_bytes == 0
        # Big files eliminated at Stage 2 partial hashing -> only 2 small files full-hashed
        assert report.partial_hashed_files == 2
        assert report.full_hashed_files == 2


def test_partial_hash_collision_resolved_by_full_sha256(tmp_path: Path) -> None:
    """Files matching on first and last 64 KiB but differing in the middle are not duplicates."""
    root = (tmp_path / "partial_collision").resolve()
    root.mkdir()
    head = b"H" * 65_536
    tail = b"T" * 65_536
    (root / "col_1.bin").write_bytes(head + b"MIDDLE_ONE" + tail)
    (root / "col_2.bin").write_bytes(head + b"MIDDLE_TWO" + tail)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        report = DuplicateDetector(db).detect(sid)

        assert report.partial_hashed_files == 2
        assert report.full_hashed_files == 2
        assert report.duplicate_groups == ()
        assert report.estimated_duplicate_bytes == 0


def test_empty_files_excluded_by_default_and_configurable(tmp_path: Path) -> None:
    """Empty files are excluded when min_file_size_bytes=1 and grouped when set to 0."""
    root = (tmp_path / "empty_files").resolve()
    root.mkdir()
    (root / "empty_a.txt").write_bytes(b"")
    (root / "empty_b.txt").write_bytes(b"")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id

        default_report = DuplicateDetector(db).detect(sid)
        assert default_report.skipped_empty_files == 2
        assert default_report.size_candidate_files == 0
        assert default_report.duplicate_groups == ()
        assert default_report.estimated_duplicate_bytes == 0

        zero_ok_report = DuplicateDetector(db, min_file_size_bytes=0).detect(sid)
        assert zero_ok_report.skipped_empty_files == 0
        assert zero_ok_report.size_candidate_files == 2
        assert len(zero_ok_report.duplicate_groups) == 1
        assert zero_ok_report.estimated_duplicate_bytes == 0


def test_large_files_streamed_in_bounded_chunks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Large files stream in bounded chunks without reading the entire file in one call."""
    root = (tmp_path / "large_stream").resolve()
    root.mkdir()
    payload = (b"0123456789ABCDEF" * 65_536) + b"TAIL"  # ~1 MiB + 4 B
    (root / "large_a.bin").write_bytes(payload)
    (root / "large_b.bin").write_bytes(payload)

    max_read_arg = 0
    read_calls = 0
    real_read = os.read

    def tracking_read(fd: int, n: int) -> bytes:
        nonlocal max_read_arg, read_calls
        read_calls += 1
        max_read_arg = max(max_read_arg, n)
        return real_read(fd, n)

    monkeypatch.setattr(os, "read", tracking_read)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        hasher = FileHasher(chunk_size=65_536, partial_chunk_size=16_384)
        report = DuplicateDetector(db, hasher=hasher).detect(sid)

        assert len(report.duplicate_groups) == 1
        assert report.duplicate_groups[0].sha256 == hashlib.sha256(payload).hexdigest()
        assert max_read_arg <= 65_536
        assert read_calls > 10


def test_permission_errors_and_missing_files_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PermissionError and FileNotFoundError are isolated per file without aborting other groups."""
    root = (tmp_path / "errors_root").resolve()
    root.mkdir()
    good_a = root / "good_a.txt"
    good_b = root / "good_b.txt"
    locked_1 = root / "locked_1.txt"
    locked_2 = root / "locked_2.txt"
    deleted_1 = root / "deleted_1.txt"
    surviving_1 = root / "deleted_2.txt"

    for p in (good_a, good_b):
        p.write_bytes(b"GOOD_CONTENT")
    for p in (locked_1, locked_2):
        p.write_bytes(b"LOCKED_DATA_123")
    for p in (deleted_1, surviving_1):
        p.write_bytes(b"MISSING_PAIR_999")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        deleted_1.unlink()

        real_open_safe = hasher_mod._open_safe_readonly_fd

        def fake_open_safe(path: Path, *, root_path: Path | None = None) -> int:
            if path == locked_1:
                raise PermissionError("Access denied")
            return real_open_safe(path, root_path=root_path)

        monkeypatch.setattr(hasher_mod, "_open_safe_readonly_fd", fake_open_safe)

        report = DuplicateDetector(db).detect(sid)

        assert len(report.duplicate_groups) == 1
        assert report.duplicate_groups[0].estimated_duplicate_bytes == len(b"GOOD_CONTENT")
        error_types = {e.path.name: e.error_type for e in report.errors}
        assert error_types["locked_1.txt"] == "PermissionError"
        assert error_types["deleted_1.txt"] == "FileNotFoundError"


def test_file_modified_during_hashing_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file whose size or mtime_ns changes mid-hash is rejected via post-fstat verification."""
    root = (tmp_path / "mid_hash").resolve()
    root.mkdir()
    f1 = root / "f1.bin"
    f2 = root / "f2.bin"
    f1.write_bytes(b"same-bytes-123456")
    f2.write_bytes(b"same-bytes-123456")

    real_fstat = os.fstat
    calls_for_fstat = 0

    def mutating_fstat(fd: int) -> os.stat_result:
        nonlocal calls_for_fstat
        st = real_fstat(fd)
        calls_for_fstat += 1
        # On the 2nd fstat call (post-read check of f1), simulate mtime_ns change
        if calls_for_fstat == 2:
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_size=st.st_size,
                st_mtime=st.st_mtime,
                st_mtime_ns=st.st_mtime_ns + 5000,
                st_dev=st.st_dev,
                st_ino=st.st_ino,
                st_nlink=st.st_nlink,
            )  # type: ignore[return-value]
        return st

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        monkeypatch.setattr(os, "fstat", mutating_fstat)

        report = DuplicateDetector(db).detect(sid)

        assert report.duplicate_groups == ()
        assert len(report.errors) == 1
        assert report.errors[0].error_type == FileModifiedDuringHashError.__name__


def test_snapshot_size_mtime_mismatch_and_null_timestamp(tmp_path: Path) -> None:
    """Stale size/mtime vs snapshot and NULL modified_at records are rejected safely."""
    root = (tmp_path / "snapshot_check").resolve()
    root.mkdir()
    resized = root / "resized.txt"
    retouched = root / "retouched.txt"
    null_mtime = root / "null_mtime.txt"
    peer = root / "peer.txt"

    content = b"1234567890"
    for p in (resized, retouched, null_mtime, peer):
        p.write_bytes(content)

    # Synthetic session with accurate peer, stale retouched mtime, resized, and NULL mtime
    peer_entry = _entry_from_disk(peer)
    retouched_entry = FileEntry(
        name=retouched.name,
        path=retouched,
        extension=".txt",
        size_bytes=len(content),
        created_at=peer_entry.created_at,
        modified_at=peer_entry.modified_at - timedelta(seconds=1),  # 1s drift from live mtime
        accessed_at=peer_entry.accessed_at,
    )
    null_entry = FileEntry(
        name=null_mtime.name,
        path=null_mtime,
        extension=".txt",
        size_bytes=len(content),
        created_at=None,
        modified_at=None,
        accessed_at=None,
    )
    resized_entry = FileEntry(
        name=resized.name,
        path=resized,
        extension=".txt",
        size_bytes=len(content),
        created_at=peer_entry.created_at,
        modified_at=peer_entry.modified_at,
        accessed_at=peer_entry.accessed_at,
    )

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = _persist_synthetic_session(
            db,
            root,
            [peer_entry, retouched_entry, null_entry, resized_entry],
        )
        # Mutate resized file size after scan
        resized.write_bytes(b"1234567890_LONGER")

        report = DuplicateDetector(db).detect(sid)

        assert report.duplicate_groups == ()
        by_name = {e.path.name: e for e in report.errors}
        assert by_name["null_mtime.txt"].error_type == "MissingSnapshotTimestamp"
        assert by_name["retouched.txt"].error_type == SnapshotMismatchError.__name__
        assert by_name["resized.txt"].error_type == SnapshotMismatchError.__name__


def test_symlinks_junctions_and_windows_reparse_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rejects missing/outside root_path, symlinks/reparse points, and cleans native handles."""
    root = (tmp_path / "links").resolve()
    sub = root / "sub_a" / "sub_b"
    sub.mkdir(parents=True)
    real_file = sub / "real.txt"
    real_file.write_bytes(b"real-bytes")
    outside_file = (tmp_path / "outside.txt").resolve()
    outside_file.write_bytes(b"outside")

    # 1. Path-level symlink / junction guard
    monkeypatch.setattr(hasher_mod, "_is_path_link_or_junction", lambda p: p == real_file)
    with pytest.raises(SymlinkOrReparsePointError):
        FileHasher().hash_full(real_file, root_path=root)
    monkeypatch.undo()

    # 2. Outside-root rejection (both Windows and POSIX)
    with pytest.raises(UnsafeFileError, match="outside root_path"):
        FileHasher().hash_full(outside_file, root_path=root)

    # 3. Windows-specific mandatory root_path & NtCreateFile / RootDirectory safety
    if sys.platform == "win32":
        with pytest.raises(ValueError, match="root_path is required"):
            FileHasher().hash_full(real_file)

        # Track every handle opened and closed during mocked NtCreateFile traversal
        class _FakeWin32Harness:
            def __init__(self, *, fail_stage: str | None = None) -> None:
                self.fail_stage = fail_stage
                self.next_handle = 100
                self.opened_handles: list[int] = []
                self.closed_handles: list[int] = []
                self.nt_calls: list[tuple[int, str, bool]] = []
                self._attrs_by_handle: dict[int, tuple[int, int]] = {}
                self._call_index = 0

            def alloc_handle(self, attrs: int, tag: int = 0) -> int:
                self.next_handle += 1
                h = self.next_handle
                self.opened_handles.append(h)
                self._attrs_by_handle[h] = (attrs, tag)
                return h

            def create_file_w(self, *args: Any) -> int:
                if self.fail_stage == "root_reparse":
                    return self.alloc_handle(
                        0x10 | hasher_mod._FILE_ATTRIBUTE_REPARSE_POINT, 0xA0000003
                    )
                return self.alloc_handle(0x10)

            def nt_create_file(
                self,
                out_handle_ptr: Any,
                desired_access: int,
                obj_attrs_ptr: Any,
                *rest: Any,
            ) -> int:
                self._call_index += 1
                obj_attrs = obj_attrs_ptr._obj
                root_dir = int(obj_attrs.RootDirectory)
                comp_name = obj_attrs.ObjectName.contents.Buffer
                create_opts = rest[5]
                is_dir = bool(create_opts & 0x00000001)
                self.nt_calls.append((root_dir, comp_name, is_dir))

                attrs = 0x10 if is_dir else 0x20
                tag = 0
                if self.fail_stage == "dir1_reparse" and self._call_index == 1:
                    attrs |= hasher_mod._FILE_ATTRIBUTE_REPARSE_POINT
                    tag = 0xA0000003
                elif (self.fail_stage == "dir2_reparse" and self._call_index == 2) or (
                    self.fail_stage == "leaf_reparse" and not is_dir
                ):
                    attrs |= hasher_mod._FILE_ATTRIBUTE_REPARSE_POINT
                    tag = 0xA000000C

                h = self.alloc_handle(attrs, tag)
                out_handle_ptr._obj.value = h
                return 0  # STATUS_SUCCESS

            def get_info(self, h: int, cls: int, buf: Any, size: int) -> int:
                if self.fail_stage == "attr_api_fail" and h == self.opened_handles[-1]:
                    return 0
                attrs, tag = self._attrs_by_handle[h]
                info = hasher_mod._FILE_ATTRIBUTE_TAG_INFO.from_address(
                    hasher_mod.ctypes.addressof(buf._obj)
                )
                info.FileAttributes = attrs
                info.ReparseTag = tag
                return 1

            def get_type(self, h: int) -> int:
                return 3 if self.fail_stage == "non_disk" else 1

            def get_final_path(self, h: int, buf: Any, size: int, flags: int) -> int:
                if self.fail_stage == "final_path_fail":
                    return 0
                target_str = (
                    f"\\\\?\\{tmp_path / 'redirected' / 'evil.txt'}"
                    if self.fail_stage == "final_path_mismatch"
                    else f"\\\\?\\{real_file}"
                )
                buf.value = target_str
                return len(target_str)

            def open_osfhandle(self, h: int, flags: int) -> int:
                if self.fail_stage == "osfhandle_fail":
                    raise OSError("cannot wrap handle")
                # Mark as transferred to C fd (simulating os.close(fd) cleanup)
                return 9001

            def close_handle(self, h: int) -> int:
                self.closed_handles.append(h)
                return 1

        def install_harness(stage: str | None) -> _FakeWin32Harness:
            h = _FakeWin32Harness(fail_stage=stage)
            monkeypatch.setattr(hasher_mod._kernel32, "CreateFileW", h.create_file_w)
            monkeypatch.setattr(hasher_mod._ntdll, "NtCreateFile", h.nt_create_file)
            monkeypatch.setattr(hasher_mod._kernel32, "GetFileInformationByHandleEx", h.get_info)
            monkeypatch.setattr(hasher_mod._kernel32, "GetFileType", h.get_type)
            monkeypatch.setattr(hasher_mod._kernel32, "GetFinalPathNameByHandleW", h.get_final_path)
            monkeypatch.setattr(hasher_mod._kernel32, "CloseHandle", h.close_handle)
            monkeypatch.setattr(hasher_mod._msvcrt, "open_osfhandle", h.open_osfhandle)
            return h

        # 3a. Successful chained RootDirectory traversal closes intermediate handles cleanly
        ok_harness = install_harness(None)
        fd = hasher_mod._open_no_follow_windows(real_file, root_path=root)
        assert fd == 9001
        # Verify RootDirectory chaining: h101 -> sub_a (h102) -> sub_b (h103) -> real.txt (h104)
        assert ok_harness.nt_calls == [
            (101, "sub_a", True),
            (102, "sub_b", True),
            (103, "real.txt", False),
        ]
        # Intermediate handles (101, 102, 103) closed once; leaf (104) transferred to fd
        assert ok_harness.closed_handles == [101, 102, 103]

        # 3b. Every failure stage fails closed and cleans up every opened handle once
        failure_cases: list[tuple[str, type[BaseException]]] = [
            ("root_reparse", SymlinkOrReparsePointError),
            ("dir1_reparse", SymlinkOrReparsePointError),
            ("dir2_reparse", SymlinkOrReparsePointError),
            ("leaf_reparse", SymlinkOrReparsePointError),
            ("attr_api_fail", UnsafeFileError),
            ("non_disk", UnsafeFileError),
            ("final_path_fail", UnsafeFileError),
            ("final_path_mismatch", UnsafeFileError),
            ("osfhandle_fail", OSError),
        ]
        for stage, expected_exc in failure_cases:
            fail_h = install_harness(stage)
            with pytest.raises(expected_exc):
                hasher_mod._open_no_follow_windows(real_file, root_path=root)
            assert sorted(fail_h.closed_handles) == sorted(fail_h.opened_handles)
            assert len(fail_h.closed_handles) == len(set(fail_h.closed_handles))


def test_real_symlink_refused_when_supported(tmp_path: Path) -> None:
    """Real OS symbolic links are refused if encountered in a candidate path."""
    target = tmp_path / "target.txt"
    link = tmp_path / "link.txt"
    target.write_bytes(b"abc")
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symbolic links are not permitted in this environment: {exc}")

    with pytest.raises(SymlinkOrReparsePointError):
        FileHasher().hash_full(link, root_path=tmp_path)


def test_hard_links_collapsed_accurately_for_physical_identity(tmp_path: Path) -> None:
    """Hard links do not inflate wasted storage; independent copies are counted once each."""
    root = (tmp_path / "hardlinks").resolve()
    root.mkdir()
    hl_only_a = root / "hl_only_a.bin"
    hl_only_b = root / "hl_only_b.bin"
    mixed_orig = root / "mixed_orig.bin"
    mixed_link = root / "mixed_link.bin"
    mixed_copy = root / "mixed_copy.bin"

    hl_only_a.write_bytes(b"HARDLINK_ONLY_" * 10)
    mixed_orig.write_bytes(b"MIXED_CONTENT_" * 10)
    mixed_copy.write_bytes(b"MIXED_CONTENT_" * 10)
    try:
        os.link(hl_only_a, hl_only_b)
        os.link(mixed_orig, mixed_link)
    except OSError as exc:
        pytest.skip(f"Hard links are not supported in this directory: {exc}")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        report = DuplicateDetector(db).detect(sid)

        # Hard-link-only pair has 1 physical copy -> separated into hard_link_only_groups
        assert len(report.hard_link_only_groups) == 1
        hl_group = report.hard_link_only_groups[0]
        assert hl_group.total_path_count == 2
        assert hl_group.distinct_physical_copies == 1
        assert hl_group.has_hard_links is True
        assert hl_group.estimated_duplicate_bytes == 0

        # Mixed group has 3 paths but 2 physical copies -> only 1 * size estimated duplicate bytes
        assert len(report.duplicate_groups) == 1
        mx_group = report.duplicate_groups[0]
        assert mx_group.total_path_count == 3
        assert mx_group.distinct_physical_copies == 2
        assert mx_group.has_hard_links is True
        assert mx_group.estimated_duplicate_bytes == len(b"MIXED_CONTENT_" * 10)
        assert report.estimated_duplicate_bytes == len(b"MIXED_CONTENT_" * 10)


def test_hard_links_collapsed_deterministically_via_physical_identity(tmp_path: Path) -> None:
    """Deterministically verifies hard-link collapsing and Stage 2->3 hash reuse."""
    root = (tmp_path / "det_hardlinks").resolve()
    root.mkdir()
    hl_a = root / "hl_a.bin"
    hl_b = root / "hl_b.bin"
    mx_1 = root / "mx_1.bin"
    mx_2 = root / "mx_2.bin"
    mx_copy = root / "mx_copy.bin"

    # Use > 128 KiB files so Stage 2 partial hashing + Stage 3 physical-ID caching both run
    hl_payload = b"HL_ONLY_" * 20_000  # 160,000 B
    mx_payload = b"MIXED___" * 21_000  # 168,000 B
    hl_a.write_bytes(hl_payload)
    hl_b.write_bytes(hl_payload)
    mx_1.write_bytes(mx_payload)
    mx_2.write_bytes(mx_payload)
    mx_copy.write_bytes(mx_payload)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        real_hasher = FileHasher()

        identity_map: dict[Path, tuple[int, int, int]] = {
            hl_a: (10, 1001, 2),
            hl_b: (10, 1001, 2),
            mx_1: (10, 2002, 2),
            mx_2: (10, 2002, 2),
            mx_copy: (10, 3003, 1),
        }

        class _HardLinkSimHasher:
            chunk_size = real_hasher.chunk_size
            partial_chunk_size = real_hasher.partial_chunk_size

            def _override(
                self, path: str | Path, res: FileHashResult | None
            ) -> FileHashResult | None:
                if res is None:
                    return None
                dev, ino, nlink = identity_map[Path(path)]
                return FileHashResult(
                    digest=res.digest,
                    size_bytes=res.size_bytes,
                    modified_at=res.modified_at,
                    mtime_ns=res.mtime_ns,
                    device_id=dev,
                    inode=ino,
                    nlink=nlink,
                    physical_identity_known=True,
                    bytes_read=res.bytes_read,
                )

            def hash_partial(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                return self._override(path, real_hasher.hash_partial(path, *args, **kwargs))

            def hash_full(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                return self._override(path, real_hasher.hash_full(path, *args, **kwargs))

            def verify_metadata(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                return self._override(path, real_hasher.verify_metadata(path, *args, **kwargs))

        report = DuplicateDetector(
            db,
            hasher=_HardLinkSimHasher(),  # type: ignore[arg-type]
        ).detect(sid)

        assert len(report.hard_link_only_groups) == 1
        hl_grp = report.hard_link_only_groups[0]
        assert hl_grp.total_path_count == 2
        assert hl_grp.distinct_physical_copies == 1
        assert hl_grp.has_hard_links is True
        assert hl_grp.estimated_duplicate_bytes == 0

        assert len(report.duplicate_groups) == 1
        mx_grp = report.duplicate_groups[0]
        assert mx_grp.total_path_count == 3
        assert mx_grp.distinct_physical_copies == 2
        assert mx_grp.has_hard_links is True
        assert mx_grp.estimated_duplicate_bytes == len(mx_payload)
        assert report.estimated_duplicate_bytes == len(mx_payload)
        # 5 partial hashes, but only 3 physical files full-hashed (1 for hl_only, 2 for mixed)
        assert report.partial_hashed_files == 5
        assert report.full_hashed_files == 3


def test_stage3_alias_replacement_and_unlink_detected_without_rehashing(tmp_path: Path) -> None:
    """Stage 3 alias revalidation catches unlinked or replaced aliases without re-reading bytes."""
    root = (tmp_path / "alias_reval").resolve()
    root.mkdir()
    mx_1 = root / "mx_1.bin"
    mx_2_unlinked = root / "mx_2_unlinked.bin"
    mx_3_replaced = root / "mx_3_replaced.bin"
    mx_copy = root / "mx_copy.bin"

    payload = b"ALIAS_REVAL_" * 15_000  # 180,000 B (> 128 KiB)
    for p in (mx_1, mx_2_unlinked, mx_3_replaced, mx_copy):
        p.write_bytes(payload)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        real_hasher = FileHasher()
        full_hash_calls: list[Path] = []
        verify_calls: list[Path] = []

        class _MutatingAliasHasher:
            chunk_size = real_hasher.chunk_size
            partial_chunk_size = real_hasher.partial_chunk_size

            def _with_id(
                self,
                path: Path,
                res: FileHashResult | None,
                *,
                dev: int,
                ino: int,
                nlink: int,
            ) -> FileHashResult | None:
                if res is None:
                    return None
                return FileHashResult(
                    digest=res.digest,
                    size_bytes=res.size_bytes,
                    modified_at=res.modified_at,
                    mtime_ns=res.mtime_ns,
                    device_id=dev,
                    inode=ino,
                    nlink=nlink,
                    physical_identity_known=True,
                    bytes_read=res.bytes_read,
                )

            def hash_partial(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                p = Path(path)
                res = real_hasher.hash_partial(p, *args, **kwargs)
                if p in (mx_1, mx_2_unlinked, mx_3_replaced):
                    return self._with_id(p, res, dev=10, ino=5000, nlink=3)
                return self._with_id(p, res, dev=10, ino=6000, nlink=1)

            def hash_full(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                p = Path(path)
                full_hash_calls.append(p)
                res = real_hasher.hash_full(p, *args, **kwargs)
                if p == mx_1:
                    # Simulate mx_2 being deleted and mx_3 replaced between Stage 2 and Stage 3
                    mx_2_unlinked.unlink()
                    return self._with_id(p, res, dev=10, ino=5000, nlink=3)
                return self._with_id(p, res, dev=10, ino=6000, nlink=1)

            def verify_metadata(
                self, path: str | Path, *args: Any, **kwargs: Any
            ) -> FileHashResult | None:
                p = Path(path)
                verify_calls.append(p)
                res = real_hasher.verify_metadata(p, *args, **kwargs)
                if p == mx_3_replaced:
                    # Replaced by a different inode (7777, nlink=1)
                    return self._with_id(p, res, dev=10, ino=7777, nlink=1)
                return self._with_id(p, res, dev=10, ino=5000, nlink=3)

        report = DuplicateDetector(
            db,
            hasher=_MutatingAliasHasher(),  # type: ignore[arg-type]
        ).detect(sid)

        # mx_1 and mx_copy confirmed; aliases were never full-hashed again
        assert full_hash_calls == [mx_1, mx_copy]
        assert verify_calls == [mx_2_unlinked, mx_3_replaced]

        assert len(report.duplicate_groups) == 1
        grp = report.duplicate_groups[0]
        assert [e.path for e in grp.entries] == [mx_1, mx_copy]
        assert grp.estimated_duplicate_bytes == len(payload)

        err_by_name = {e.path.name: e.error_type for e in report.errors}
        assert err_by_name["mx_2_unlinked.bin"] == "FileNotFoundError"
        assert err_by_name["mx_3_replaced.bin"] == PhysicalIdentityChangedError.__name__


def test_unknown_physical_identity_never_merged_and_flags_uncertainty(tmp_path: Path) -> None:
    """When st_dev or st_ino is 0, paths are never merged and uncertainty is reported."""
    root = (tmp_path / "unknown_id").resolve()
    root.mkdir()
    f1 = root / "u1.bin"
    f2 = root / "u2.bin"
    f1.write_bytes(b"SAME_DATA")
    f2.write_bytes(b"SAME_DATA")

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        real_hasher = FileHasher()

        class _UnknownIdentityHasher:
            chunk_size = real_hasher.chunk_size
            partial_chunk_size = real_hasher.partial_chunk_size

            def hash_partial(self, *args: Any, **kwargs: Any) -> FileHashResult | None:
                res = real_hasher.hash_partial(*args, **kwargs)
                if res is None:
                    return None
                return FileHashResult(
                    digest=res.digest,
                    size_bytes=res.size_bytes,
                    modified_at=res.modified_at,
                    mtime_ns=res.mtime_ns,
                    device_id=None,
                    inode=None,
                    nlink=2,  # Even with nlink=2, unknown ID must NEVER merge paths
                    physical_identity_known=False,
                    bytes_read=res.bytes_read,
                )

            def hash_full(self, *args: Any, **kwargs: Any) -> FileHashResult | None:
                res = real_hasher.hash_full(*args, **kwargs)
                if res is None:
                    return None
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

            def verify_metadata(self, *args: Any, **kwargs: Any) -> FileHashResult | None:
                res = real_hasher.verify_metadata(*args, **kwargs)
                if res is None:
                    return None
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

        report = DuplicateDetector(
            db,
            hasher=_UnknownIdentityHasher(),  # type: ignore[arg-type]
        ).detect(sid)

        assert len(report.duplicate_groups) == 1
        grp = report.duplicate_groups[0]
        assert grp.distinct_physical_copies == 2
        assert grp.has_unknown_physical_identity is True
        assert all(not e.physical_identity_known for e in grp.entries)
        assert report.unknown_physical_identity_files == 2
        assert (
            "Physical file identity (st_dev, st_ino) could not be established" in report.disclaimer
        )


def test_cancellation_and_progress_reporting(tmp_path: Path) -> None:
    """CancellationToken stops detection cleanly and progress callbacks emit stages."""
    root = (tmp_path / "cancel_prog").resolve()
    root.mkdir()
    for idx in range(4):
        (root / f"f_{idx}.bin").write_bytes(b"CHUNK" * 40_000)

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id

        # 1. Pre-cancelled token returns empty cancelled report
        pre_token = CancellationToken()
        pre_token.cancel()
        pre_events: list[DuplicateProgress] = []
        pre_report = DuplicateDetector(db).detect(
            sid,
            cancellation_token=pre_token,
            progress_callback=pre_events.append,
        )
        assert pre_report.cancelled is True
        assert pre_report.duplicate_groups == ()
        assert pre_events[0].stage == "querying_candidates"

        # 2. Mid-run cancellation during hashing stops early and reports progress
        mid_token = CancellationToken()
        mid_events: list[DuplicateProgress] = []

        def on_progress(ev: DuplicateProgress) -> None:
            mid_events.append(ev)
            if ev.stage == "full_hashing":
                mid_token.cancel()

        mid_report = DuplicateDetector(db).detect(
            sid,
            cancellation_token=mid_token,
            progress_callback=on_progress,
        )
        assert mid_report.cancelled is True
        assert any(e.stage == "partial_hashing" for e in mid_events)
        assert any(e.stage == "full_hashing" for e in mid_events)


def test_invalid_and_incomplete_sessions_rejected(tmp_path: Path) -> None:
    """Non-completed sessions and invalid/missing session IDs raise explicit errors."""
    root = (tmp_path / "bad_sessions").resolve()
    root.mkdir()

    with DatabaseManager(tmp_path / "ssg.db") as db:
        running_id = _persist_synthetic_session(db, root, [], status="running")
        cancelled_id = _persist_synthetic_session(db, root, [], status="cancelled")
        failed_id = _persist_synthetic_session(db, root, [], status="failed")

        detector = DuplicateDetector(db)

        with pytest.raises(ValueError, match="positive integer"):
            detector.detect(0)
        with pytest.raises(ValueError, match="positive integer"):
            detector.detect(-1)
        with pytest.raises(ValueError, match="positive integer"):
            detector.detect(True)  # type: ignore[arg-type]
        with pytest.raises(SessionNotFoundError):
            detector.detect(999999)

        for incomplete_id in (running_id, cancelled_id, failed_id):
            with pytest.raises(IncompleteSessionError, match="only 'completed' sessions"):
                detector.detect(incomplete_id)

    with pytest.raises(DatabaseClosedError):
        DuplicateDetector(db).detect(running_id)


def test_unicode_bmp_and_non_bmp_emoji_paths_integration(tmp_path: Path) -> None:
    """Real filesystem integration test for ASCII, BMP, and non-BMP emoji paths."""
    root = (tmp_path / "unicode_root").resolve()
    emoji_dir = root / "\U0001f4c2_folder" / "\U0001f525_nested"
    emoji_dir.mkdir(parents=True)

    emoji_file_a = root / "\U0001f680_rocket.txt"
    emoji_file_b = emoji_dir / "\U0001f9ec\U0001f680\U0001f389_multi_\U0001f9ea.dat"
    bmp_unicode_file = emoji_dir / "caf\u00e9_\u65e5\u672c\u8a9e.txt"
    ascii_file = root / "plain_ascii.txt"

    dup_payload = b"UNICODE_DUPLICATE_PAYLOAD_" * 5_500  # > 128 KiB to exercise Stage 2 + Stage 3
    other_payload = b"OTHER_BMP_ASCII_" * 100

    emoji_file_a.write_bytes(dup_payload)
    emoji_file_b.write_bytes(dup_payload)
    bmp_unicode_file.write_bytes(other_payload)
    ascii_file.write_bytes(other_payload)

    expected_dup_sha = hashlib.sha256(dup_payload).hexdigest()
    expected_other_sha = hashlib.sha256(other_payload).hexdigest()

    hasher = FileHasher()
    assert hasher.hash_full(emoji_file_a, root_path=root).digest == expected_dup_sha  # type: ignore[union-attr]
    assert hasher.hash_full(emoji_file_b, root_path=root).digest == expected_dup_sha  # type: ignore[union-attr]
    assert hasher.hash_full(bmp_unicode_file, root_path=root).digest == expected_other_sha  # type: ignore[union-attr]
    assert hasher.hash_full(ascii_file, root_path=root).digest == expected_other_sha  # type: ignore[union-attr]

    with DatabaseManager(tmp_path / "ssg.db") as db:
        sid = ScanService(db).run_scan(root).session.id
        report = DuplicateDetector(db).detect(sid)

        assert report.errors == ()
        assert len(report.duplicate_groups) == 2
        by_sha = {g.sha256: g for g in report.duplicate_groups}
        assert {e.path for e in by_sha[expected_dup_sha].entries} == {emoji_file_a, emoji_file_b}
        assert {e.path for e in by_sha[expected_other_sha].entries} == {
            bmp_unicode_file,
            ascii_file,
        }


def test_windows_nt_open_relative_length_ntstatus_and_extended_path_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validates UTF-16LE max component length, unsigned NTSTATUS hex, and \\\\?\\ rejection."""
    if sys.platform != "win32":
        pytest.skip("Windows-specific NtCreateFile behavior")

    root = (tmp_path / "win_compat").resolve()
    root.mkdir()
    sample = root / "sample.txt"
    sample.write_bytes(b"hello")

    # Extended \\?\ path fails closed cleanly without weakening root_path containment
    extended_path = Path("\\\\?\\" + str(sample))
    with pytest.raises(UnsafeFileError, match="outside root_path"):
        FileHasher().hash_full(extended_path, root_path=root)

    # UTF-16LE component length above 0xFFFC is rejected before calling NtCreateFile
    oversized_non_bmp = "\U0001f680" * 16_384  # 65,536 UTF-16LE bytes (> 0xFFFC)
    with pytest.raises(UnsafeFileError, match="exceeds UNICODE_STRING maximum"):
        hasher_mod._nt_open_relative(1, oversized_non_bmp, root / "x", is_directory=False)

    # Unmapped negative NTSTATUS formats as unsigned 32-bit hex (e.g. 0xc000009a)
    monkeypatch.setattr(hasher_mod._ntdll, "NtCreateFile", lambda *args: -1073741670)
    monkeypatch.setattr(hasher_mod._ntdll, "RtlNtStatusToDosError", lambda status: 0)
    with pytest.raises(UnsafeFileError, match="NTSTATUS=0xc000009a"):
        hasher_mod._nt_open_relative(1, "item.txt", sample, is_directory=False)
