"""Automated tests for the Smart Storage Guardian read-only file scanner."""

from __future__ import annotations

import io
import json
import os
import sys
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ssg_engine.cli import main as cli_main
from ssg_engine.core.models import CancellationToken
from ssg_engine.scanner.file_scanner import FileScanner, scan_directory


def test_scan_normal_files(tmp_path: Path) -> None:
    """Scanner collects metadata and totals for normal files in a directory."""
    file_a = tmp_path / "notes.txt"
    file_b = tmp_path / "data.bin"
    file_a.write_text("hello world", encoding="utf-8")
    file_b.write_bytes(b"\x00\x01\x02\x03\x04")

    result = scan_directory(tmp_path)

    assert result.root_path == tmp_path.resolve()
    assert result.total_files == 2
    assert result.total_folders == 0
    assert result.total_size_bytes == 11 + 5
    assert result.skipped_symlinks == 0
    assert result.errors == []
    assert result.cancelled is False

    by_name = {entry.name: entry for entry in result.files}
    assert set(by_name) == {"notes.txt", "data.bin"}

    notes = by_name["notes.txt"]
    assert notes.path.is_absolute()
    assert notes.path == file_a.resolve()
    assert notes.extension == ".txt"
    assert notes.size_bytes == 11
    assert notes.modified_at is not None
    assert notes.modified_at.tzinfo == UTC
    if notes.created_at is not None:
        assert notes.created_at.tzinfo == UTC
    if notes.accessed_at is not None:
        assert notes.accessed_at.tzinfo == UTC


def test_scan_nested_directories(tmp_path: Path) -> None:
    """Scanner recursively traverses nested directories and counts folders accurately."""
    sub_a = tmp_path / "alpha"
    sub_b = sub_a / "beta"
    empty_sub = tmp_path / "empty_folder"
    sub_b.mkdir(parents=True)
    empty_sub.mkdir()

    (tmp_path / "root.txt").write_bytes(b"123")
    (sub_a / "mid.txt").write_bytes(b"12345")
    (sub_b / "deep.log").write_bytes(b"1234567")

    result = FileScanner().scan(tmp_path)

    assert result.total_folders == 3
    assert result.total_files == 3
    assert result.total_size_bytes == 15
    assert {entry.name for entry in result.files} == {"root.txt", "mid.txt", "deep.log"}


def test_scan_empty_directory_and_empty_files(tmp_path: Path) -> None:
    """Scanner handles empty directories and zero-byte files cleanly."""
    empty_result = scan_directory(tmp_path)
    assert empty_result.total_files == 0
    assert empty_result.total_folders == 0
    assert empty_result.total_size_bytes == 0
    assert empty_result.files == []

    (tmp_path / "empty_a.txt").write_bytes(b"")
    (tmp_path / "empty_b").write_bytes(b"")

    files_result = scan_directory(tmp_path)
    assert files_result.total_files == 2
    assert files_result.total_size_bytes == 0
    assert all(entry.size_bytes == 0 for entry in files_result.files)


def test_scan_multiple_extensions(tmp_path: Path) -> None:
    """Scanner normalizes extensions consistently across single, compound, and missing suffixes."""
    (tmp_path / "README").write_bytes(b"a")
    (tmp_path / "IMAGE.PNG").write_bytes(b"bb")
    (tmp_path / "archive.tar.gz").write_bytes(b"ccc")
    (tmp_path / ".env").write_bytes(b"dddd")
    (tmp_path / "config.Json").write_bytes(b"eeeee")

    result = scan_directory(tmp_path)
    extensions = {entry.name: entry.extension for entry in result.files}

    assert extensions == {
        "README": "",
        "IMAGE.PNG": ".png",
        "archive.tar.gz": ".gz",
        ".env": "",
        "config.Json": ".json",
    }


def test_scan_missing_directory_and_non_directory_path(tmp_path: Path) -> None:
    """Missing directories raise FileNotFoundError and file paths raise NotADirectoryError."""
    missing = tmp_path / "does_not_exist"
    with pytest.raises(FileNotFoundError):
        scan_directory(missing)

    regular_file = tmp_path / "single.txt"
    regular_file.write_text("content", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        scan_directory(regular_file)


def test_scan_handles_subdirectory_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PermissionError on a subdirectory is recorded without aborting the rest of the scan."""
    accessible_dir = tmp_path / "accessible"
    restricted_dir = tmp_path / "restricted"
    accessible_dir.mkdir()
    restricted_dir.mkdir()

    (accessible_dir / "ok.txt").write_bytes(b"1234")
    (restricted_dir / "secret.txt").write_bytes(b"999999")

    real_scandir = os.scandir

    def fake_scandir(path: Path | str) -> Any:
        if Path(path) == restricted_dir.resolve():
            raise PermissionError("Access is denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", fake_scandir)

    result = scan_directory(tmp_path)

    assert result.total_files == 1
    assert result.total_folders == 2
    assert result.total_size_bytes == 4
    assert [entry.name for entry in result.files] == ["ok.txt"]
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "PermissionError"
    assert result.errors[0].path == restricted_dir.resolve()


def test_scan_handles_file_stat_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PermissionError while reading file stat metadata is captured as a non-fatal ScanError."""
    good_file = tmp_path / "good.txt"
    locked_file = tmp_path / "locked.txt"
    good_file.write_bytes(b"ok")
    locked_file.write_bytes(b"locked")

    real_scandir = os.scandir

    class _LockedDirEntry:
        def __init__(self, inner: os.DirEntry[str]) -> None:
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def is_symlink(self) -> bool:
            return self._inner.is_symlink()

        def is_junction(self) -> bool:
            return self._inner.is_junction()

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            return self._inner.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, *, follow_symlinks: bool = True) -> bool:
            return self._inner.is_file(follow_symlinks=follow_symlinks)

        def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
            if self.name == "locked.txt":
                raise PermissionError("Cannot stat locked file")
            return self._inner.stat(follow_symlinks=follow_symlinks)

    class _WrappedScandir:
        def __init__(self, ctx: Any) -> None:
            self._ctx = ctx

        def __enter__(self) -> _WrappedScandir:
            self._it = self._ctx.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self._ctx.__exit__(*args)

        def __iter__(self) -> _WrappedScandir:
            return self

        def __next__(self) -> _LockedDirEntry:
            return _LockedDirEntry(next(self._it))

    def fake_scandir(path: Path | str) -> Any:
        return _WrappedScandir(real_scandir(path))

    monkeypatch.setattr(os, "scandir", fake_scandir)

    result = scan_directory(tmp_path)

    assert result.total_files == 1
    assert [entry.name for entry in result.files] == ["good.txt"]
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "PermissionError"
    assert result.errors[0].path == locked_file.resolve()


def test_scan_does_not_follow_real_symlinks_when_supported(tmp_path: Path) -> None:
    """Real file and directory symlinks are skipped rather than followed."""
    scan_root = tmp_path / "scan_root"
    external_dir = tmp_path / "external_dir"
    scan_root.mkdir()
    external_dir.mkdir()

    (scan_root / "real.txt").write_bytes(b"abc")
    external_file = external_dir / "outside.txt"
    external_file.write_bytes(b"outside-content")

    dir_link = scan_root / "link_to_dir"
    file_link = scan_root / "link_to_file.txt"

    try:
        os.symlink(external_dir, dir_link, target_is_directory=True)
        os.symlink(external_file, file_link, target_is_directory=False)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Symbolic links are not permitted in this environment: {exc}")

    result = scan_directory(scan_root)

    assert result.total_files == 1
    assert result.total_folders == 0
    assert result.total_size_bytes == 3
    assert result.skipped_symlinks == 2
    assert [entry.name for entry in result.files] == ["real.txt"]


def test_scan_skips_symlinks_and_windows_junctions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both symbolic links and Windows junctions are skipped without traversal."""
    (tmp_path / "regular.txt").write_bytes(b"12345")
    real_scandir = os.scandir

    fake_stat = SimpleNamespace(
        st_size=999,
        st_mtime=1_700_000_000.0,
        st_birthtime=1_700_000_000.0,
        st_atime=1_700_000_000.0,
    )

    class _FakeLinkEntry:
        def __init__(self, name: str, *, symlink: bool, junction: bool) -> None:
            self.name = name
            self.path = str(tmp_path / name)
            self._symlink = symlink
            self._junction = junction

        def is_symlink(self) -> bool:
            return self._symlink

        def is_junction(self) -> bool:
            return self._junction

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            return True

        def is_file(self, *, follow_symlinks: bool = True) -> bool:
            return False

        def stat(self, *, follow_symlinks: bool = True) -> Any:
            return fake_stat

    class _CombinedScandir:
        def __init__(self, ctx: Any) -> None:
            self._ctx = ctx

        def __enter__(self) -> _CombinedScandir:
            entries = list(self._ctx.__enter__())
            entries.append(_FakeLinkEntry("sym_link", symlink=True, junction=False))
            entries.append(_FakeLinkEntry("win_junction", symlink=False, junction=True))
            self._it = iter(entries)
            return self

        def __exit__(self, *args: object) -> None:
            self._ctx.__exit__(*args)

        def __iter__(self) -> _CombinedScandir:
            return self

        def __next__(self) -> Any:
            return next(self._it)

    monkeypatch.setattr(os, "scandir", lambda path: _CombinedScandir(real_scandir(path)))

    result = scan_directory(tmp_path)

    assert result.total_files == 1
    assert result.total_folders == 0
    assert result.total_size_bytes == 5
    assert result.skipped_symlinks == 2


def test_scan_supports_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cooperative cancellation halts scanning early and marks the result as cancelled."""
    for idx in range(5):
        (tmp_path / f"file_{idx}.txt").write_bytes(b"data")

    pre_cancelled = CancellationToken()
    pre_cancelled.cancel()
    immediate = scan_directory(tmp_path, cancellation_token=pre_cancelled)

    assert immediate.cancelled is True
    assert immediate.total_files == 0

    token = CancellationToken()
    real_scandir = os.scandir

    class _CancellingScandir:
        def __init__(self, ctx: Any) -> None:
            self._ctx = ctx
            self._count = 0

        def __enter__(self) -> _CancellingScandir:
            self._it = self._ctx.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self._ctx.__exit__(*args)

        def __iter__(self) -> _CancellingScandir:
            return self

        def __next__(self) -> Any:
            if self._count >= 2:
                token.cancel()
            self._count += 1
            return next(self._it)

    monkeypatch.setattr(os, "scandir", lambda path: _CancellingScandir(real_scandir(path)))
    partial = scan_directory(tmp_path, cancellation_token=token)

    assert partial.cancelled is True
    assert partial.total_files == 2


def test_scan_is_strictly_read_only(tmp_path: Path) -> None:
    """Scanning does not alter file contents or modification timestamps."""
    sample = tmp_path / "immutable.txt"
    sample.write_text("do not touch", encoding="utf-8")
    before_stat = sample.stat()

    scan_directory(tmp_path)

    after_stat = sample.stat()
    assert sample.read_text(encoding="utf-8") == "do not touch"
    assert after_stat.st_mtime_ns == before_stat.st_mtime_ns
    assert after_stat.st_size == before_stat.st_size


def test_cli_json_and_error_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI emits valid JSON on success and exits non-zero for missing paths."""
    (tmp_path / "sample.py").write_text("print('hi')\n", encoding="utf-8")

    exit_code = cli_main([str(tmp_path), "--json"])
    captured = capsys.readouterr()

    assert exit_code == 0
    payload = json.loads(captured.out)
    assert payload["total_files"] == 1
    assert payload["files"][0]["name"] == "sample.py"

    missing_code = cli_main([str(tmp_path / "missing")])
    missing_captured = capsys.readouterr()
    assert missing_code == 1
    assert "Error:" in missing_captured.err


def test_scan_handles_invalid_windows_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Out-of-range or unset Windows timestamps yield None instead of failing the scan."""
    target = tmp_path / "legacy_time.dat"
    target.write_bytes(b"data")

    real_scandir = os.scandir
    bad_stat = SimpleNamespace(
        st_size=42,
        st_birthtime=1e15,
        st_mtime=-11644473600.0,
        st_atime=float("nan"),
    )

    class _BadTimeEntry:
        def __init__(self, inner: os.DirEntry[str]) -> None:
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def is_symlink(self) -> bool:
            return False

        def is_junction(self) -> bool:
            return False

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            return False

        def is_file(self, *, follow_symlinks: bool = True) -> bool:
            return True

        def stat(self, *, follow_symlinks: bool = True) -> Any:
            return bad_stat

    class _WrappedScandir:
        def __init__(self, ctx: Any) -> None:
            self._ctx = ctx

        def __enter__(self) -> _WrappedScandir:
            self._it = self._ctx.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self._ctx.__exit__(*args)

        def __iter__(self) -> _WrappedScandir:
            return self

        def __next__(self) -> _BadTimeEntry:
            return _BadTimeEntry(next(self._it))

    monkeypatch.setattr(os, "scandir", lambda path: _WrappedScandir(real_scandir(path)))

    result = scan_directory(tmp_path)

    assert result.total_files == 1
    assert result.total_size_bytes == 42
    assert result.errors == []

    entry = result.files[0]
    assert entry.created_at is None
    assert entry.modified_at is None
    assert entry.accessed_at is None

    serialized = json.loads(json.dumps(result.to_dict()))
    assert serialized["files"][0]["modified_at"] is None


def test_scan_rechecks_queued_subdirectory_against_toctou_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Queued subdirectories that turn into symlinks/junctions before scandir are skipped."""
    subdir = tmp_path / "swapped_dir"
    subdir.mkdir()
    (subdir / "hidden.txt").write_bytes(b"should-not-scan")
    (tmp_path / "safe.txt").write_bytes(b"ok")

    real_scandir = os.scandir
    scandir_calls: list[Path] = []

    def tracking_scandir(path: Path | str) -> Any:
        scandir_calls.append(Path(path))
        return real_scandir(path)

    original_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        if self == subdir.resolve():
            return True
        return original_is_symlink(self)

    monkeypatch.setattr(os, "scandir", tracking_scandir)
    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)

    result = scan_directory(tmp_path)

    assert result.total_files == 1
    assert [entry.name for entry in result.files] == ["safe.txt"]
    assert result.total_folders == 0
    assert result.skipped_symlinks == 1
    assert subdir.resolve() not in scandir_calls


def test_scan_rejects_empty_and_whitespace_paths(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Empty and whitespace-only paths raise ValueError and exit non-zero in CLI."""
    del tmp_path  # unused; tests explicit invalid string inputs
    for invalid in ("", "   ", "\t\n"):
        with pytest.raises(ValueError, match="must not be empty"):
            scan_directory(invalid)

        exit_code = cli_main([invalid])
        captured = capsys.readouterr()
        assert exit_code == 1
        assert "Error:" in captured.err


def test_cli_unicode_output_safe_on_cp1252_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI handles non-ASCII filenames without UnicodeEncodeError on narrow console encodings."""
    (tmp_path / "unicode_报告_🚀.txt").write_text("hi", encoding="utf-8")

    # 1. Stream with cp1252 encoding and no reconfigure() method (tests fallback replacement)
    raw_buffer = io.BytesIO()
    narrow_stream = io.TextIOWrapper(raw_buffer, encoding="cp1252")

    class _NoReconfigureWrapper:
        def __init__(self, inner: io.TextIOWrapper) -> None:
            self._inner = inner
            self.encoding = inner.encoding

        def write(self, s: str) -> int:
            return self._inner.write(s)

        def flush(self) -> None:
            self._inner.flush()

    wrapped = _NoReconfigureWrapper(narrow_stream)
    monkeypatch.setattr(sys, "stdout", wrapped)

    exit_code = cli_main([str(tmp_path)])
    wrapped.flush()
    output = raw_buffer.getvalue().decode("cp1252")

    assert exit_code == 0
    assert "unicode_??_?.txt" in output

    # 2. Standard TextIOWrapper with reconfigure() upgrades cleanly to UTF-8
    utf8_buffer = io.BytesIO()
    reconfigurable_stream = io.TextIOWrapper(utf8_buffer, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", reconfigurable_stream)

    exit_code_reconf = cli_main([str(tmp_path)])
    reconfigurable_stream.flush()
    utf8_output = utf8_buffer.getvalue().decode("utf-8")

    assert exit_code_reconf == 0
    assert "unicode_报告_🚀.txt" in utf8_output
