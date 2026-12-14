"""Safe, read-only streaming file hashing and handle-relative link-safe opening."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import hashlib
import os
import stat
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ssg_engine.core.models import CancellationToken

DEFAULT_CHUNK_SIZE = 262_144  # 256 KiB
DEFAULT_PARTIAL_CHUNK_SIZE = 65_536  # 64 KiB

# Win32 / NT constants for handle-relative reparse-safe traversal
_OPEN_EXISTING = 3
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_ATTRIBUTE_DIRECTORY = 0x00000010
_FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
_FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
_FILE_TYPE_DISK = 0x0001

_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004  # READ | WRITE | DELETE
_DIR_TRAVERSE_ACCESS = 0x001000A0  # SYNCHRONIZE | FILE_READ_ATTRIBUTES | FILE_TRAVERSE
_FILE_GENERIC_READ_SYNC = (
    0x00120089  # STANDARD_RIGHTS_READ | READ_DATA | READ_ATTR | READ_EA | SYNC
)
_OBJ_CASE_INSENSITIVE = 0x00000040
_FILE_OPEN = 0x00000001
_NT_DIR_OPTIONS = 0x00200021  # FILE_DIRECTORY_FILE | FILE_SYNCHRONOUS_IO_NONALERT | OPEN_REPARSE
_NT_FILE_OPTIONS = 0x00200060  # FILE_NON_DIRECTORY_FILE | SYNCHRONOUS_IO_NONALERT | OPEN_REPARSE


class UnsafeFileError(OSError):
    """Raised when a file cannot be safely verified as a regular non-link file."""


class SymlinkOrReparsePointError(UnsafeFileError):
    """Raised when a target path or intermediate directory is a symlink/junction/reparse point."""


class SnapshotMismatchError(UnsafeFileError):
    """Raised when live file metadata disagrees with the persisted scan snapshot."""


class FileModifiedDuringHashError(UnsafeFileError):
    """Raised when a file's size or mtime changes while streaming its contents."""


class PhysicalIdentityChangedError(UnsafeFileError):
    """Raised when a hard-link alias changes physical identity before Stage 3 reuse."""


@dataclass(frozen=True, slots=True)
class FileHashResult:
    """Result of partial/full hashing or metadata verification over an open descriptor."""

    digest: str
    size_bytes: int
    modified_at: datetime
    mtime_ns: int
    device_id: int | None
    inode: int | None
    nlink: int
    physical_identity_known: bool
    bytes_read: int


def _normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _is_path_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(is_junction is not None and is_junction(path))


def _verify_intermediate_directories_posix(path: Path, root_path: Path | None) -> None:
    """Verify target lies within ``root_path`` (if given) and no ancestor is a symlink."""
    if root_path is None:
        return
    resolved_root = Path(root_path).expanduser().resolve(strict=False)
    abs_path = Path(os.path.abspath(str(path.expanduser())))
    if not abs_path.is_relative_to(resolved_root):
        raise UnsafeFileError(f"Path {abs_path} is outside root_path {resolved_root}.")

    current = abs_path.parent
    while current != resolved_root:
        if current.is_symlink():
            raise SymlinkOrReparsePointError(f"Intermediate directory is a symlink: {current}")
        parent = current.parent
        if parent == current:
            break
        current = parent


if sys.platform == "win32":
    import ctypes.wintypes as _wintypes
    import msvcrt as _msvcrt

    class _FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
        _fields_ = [
            ("FileAttributes", _wintypes.DWORD),
            ("ReparseTag", _wintypes.DWORD),
        ]

    class _UNICODE_STRING(ctypes.Structure):
        _fields_ = [
            ("Length", _wintypes.USHORT),
            ("MaximumLength", _wintypes.USHORT),
            ("Buffer", _wintypes.LPWSTR),
        ]

    class _OBJECT_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Length", _wintypes.ULONG),
            ("RootDirectory", _wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(_UNICODE_STRING)),
            ("Attributes", _wintypes.ULONG),
            ("SecurityDescriptor", _wintypes.LPVOID),
            ("SecurityQualityOfService", _wintypes.LPVOID),
        ]

    class _IO_STATUS_BLOCK(ctypes.Structure):
        _fields_ = [
            ("Status", _wintypes.LONG),
            ("Information", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [
        _wintypes.LPCWSTR,
        _wintypes.DWORD,
        _wintypes.DWORD,
        _wintypes.LPVOID,
        _wintypes.DWORD,
        _wintypes.DWORD,
        _wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = _wintypes.HANDLE
    _kernel32.GetFileInformationByHandleEx.argtypes = [
        _wintypes.HANDLE,
        ctypes.c_int,
        _wintypes.LPVOID,
        _wintypes.DWORD,
    ]
    _kernel32.GetFileInformationByHandleEx.restype = _wintypes.BOOL
    _kernel32.GetFileType.argtypes = [_wintypes.HANDLE]
    _kernel32.GetFileType.restype = _wintypes.DWORD
    _kernel32.GetFinalPathNameByHandleW.argtypes = [
        _wintypes.HANDLE,
        _wintypes.LPWSTR,
        _wintypes.DWORD,
        _wintypes.DWORD,
    ]
    _kernel32.GetFinalPathNameByHandleW.restype = _wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [_wintypes.HANDLE]
    _kernel32.CloseHandle.restype = _wintypes.BOOL

    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtCreateFile.argtypes = [
        ctypes.POINTER(_wintypes.HANDLE),
        _wintypes.ULONG,
        ctypes.POINTER(_OBJECT_ATTRIBUTES),
        ctypes.POINTER(_IO_STATUS_BLOCK),
        ctypes.c_void_p,
        _wintypes.ULONG,
        _wintypes.ULONG,
        _wintypes.ULONG,
        _wintypes.ULONG,
        _wintypes.LPVOID,
        _wintypes.ULONG,
    ]
    _ntdll.NtCreateFile.restype = _wintypes.LONG
    _ntdll.RtlNtStatusToDosError.argtypes = [_wintypes.LONG]
    _ntdll.RtlNtStatusToDosError.restype = _wintypes.ULONG

    _INVALID_HANDLE_VALUE = _wintypes.HANDLE(-1).value


def _close_handle_safe(handle: int) -> None:
    if handle and handle != _INVALID_HANDLE_VALUE:
        with contextlib.suppress(OSError):
            _kernel32.CloseHandle(handle)


def _strip_win32_extended_prefix(raw_path: str) -> Path:
    if raw_path.startswith("\\\\?\\UNC\\"):
        return Path("\\\\" + raw_path[8:])
    if raw_path.startswith("\\\\?\\"):
        return Path(raw_path[4:])
    return Path(raw_path)


def _validate_windows_handle_attributes(
    handle: int,
    display_path: Path,
    *,
    expect_directory: bool,
) -> None:
    tag_info = _FILE_ATTRIBUTE_TAG_INFO()
    ok = _kernel32.GetFileInformationByHandleEx(
        handle,
        _FILE_ATTRIBUTE_TAG_INFO_CLASS,
        ctypes.byref(tag_info),
        ctypes.sizeof(tag_info),
    )
    if not ok:
        err = ctypes.get_last_error()
        raise UnsafeFileError(
            f"Failed to verify Windows file attributes for {display_path}: {ctypes.WinError(err)}"
        )

    if tag_info.FileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
        raise SymlinkOrReparsePointError(
            f"Refusing to follow Windows reparse point "
            f"(tag=0x{tag_info.ReparseTag:08x}): {display_path}"
        )

    is_dir = bool(tag_info.FileAttributes & _FILE_ATTRIBUTE_DIRECTORY)
    if expect_directory and not is_dir:
        raise NotADirectoryError(f"Expected directory component, got file: {display_path}")
    if not expect_directory and is_dir:
        raise IsADirectoryError(f"Path is a directory, not a file: {display_path}")


def _validate_windows_disk_file_type(handle: int, display_path: Path) -> None:
    file_type = _kernel32.GetFileType(handle)
    if file_type != _FILE_TYPE_DISK:
        raise UnsafeFileError(f"Refusing non-disk file handle (type={file_type}): {display_path}")


def _validate_windows_final_path(
    handle: int,
    expected_path: Path,
    resolved_root: Path,
) -> None:
    buf_len = 512
    for _ in range(4):
        buf = ctypes.create_unicode_buffer(buf_len)
        needed = _kernel32.GetFinalPathNameByHandleW(handle, buf, buf_len, 0)
        if needed == 0:
            err = ctypes.get_last_error()
            raise UnsafeFileError(
                f"Failed to verify final path for {expected_path}: {ctypes.WinError(err)}"
            )
        if needed < buf_len:
            final_path = _strip_win32_extended_prefix(buf.value)
            if not final_path.is_relative_to(resolved_root) or final_path != expected_path:
                raise UnsafeFileError(
                    f"Opened handle resolved outside expected path: "
                    f"expected {expected_path}, got {final_path}"
                )
            return
        buf_len = needed + 1

    raise UnsafeFileError(f"Final path exceeded maximum buffer length for {expected_path}")


def _nt_open_relative(
    parent_handle: int,
    component: str,
    display_path: Path,
    *,
    is_directory: bool,
) -> int:
    if not component or "\\" in component or "/" in component or component in (".", ".."):
        raise UnsafeFileError(f"Invalid relative path component {component!r} for {display_path}")

    encoded = component.encode("utf-16-le")
    byte_len = len(encoded)
    if byte_len > 0xFFFC:
        raise UnsafeFileError(
            f"Path component UTF-16LE length ({byte_len} bytes) exceeds "
            f"UNICODE_STRING maximum (0xFFFC) for {display_path}"
        )

    # Keep a 2-byte aligned WCHAR buffer alive for the entire NtCreateFile call,
    # populated from exact UTF-16LE bytes so non-BMP surrogate pairs are preserved.
    name_buf = ctypes.create_unicode_buffer((byte_len // 2) + 1)
    ctypes.memmove(name_buf, encoded, byte_len)
    unicode_name = _UNICODE_STRING(
        Length=byte_len,
        MaximumLength=byte_len + 2,
        Buffer=ctypes.cast(name_buf, _wintypes.LPWSTR),
    )
    obj_attrs = _OBJECT_ATTRIBUTES(
        Length=ctypes.sizeof(_OBJECT_ATTRIBUTES),
        RootDirectory=parent_handle,
        ObjectName=ctypes.pointer(unicode_name),
        Attributes=_OBJ_CASE_INSENSITIVE,
        SecurityDescriptor=None,
        SecurityQualityOfService=None,
    )
    iosb = _IO_STATUS_BLOCK()
    out_handle = _wintypes.HANDLE()

    desired_access = _DIR_TRAVERSE_ACCESS if is_directory else _FILE_GENERIC_READ_SYNC
    create_options = _NT_DIR_OPTIONS if is_directory else _NT_FILE_OPTIONS

    status = _ntdll.NtCreateFile(
        ctypes.byref(out_handle),
        desired_access,
        ctypes.byref(obj_attrs),
        ctypes.byref(iosb),
        None,
        0,
        _SHARE_ALL,
        _FILE_OPEN,
        create_options,
        None,
        0,
    )
    if status < 0:
        win32_err = _ntdll.RtlNtStatusToDosError(status)
        if win32_err:
            raise ctypes.WinError(win32_err)
        unsigned_status = status & 0xFFFFFFFF
        raise UnsafeFileError(
            f"NtCreateFile failed for {display_path} (NTSTATUS=0x{unsigned_status:08x})"
        )

    raw_handle = int(out_handle.value or 0)
    if not raw_handle or raw_handle == _INVALID_HANDLE_VALUE:
        raise UnsafeFileError(f"NtCreateFile returned an invalid handle for {display_path}")
    return raw_handle


def _open_no_follow_windows(path: Path, *, root_path: Path | None = None) -> int:
    """Open ``path`` on Windows via handle-relative ``NtCreateFile`` traversal.

    Limitations:
        - Ancestor directories above ``root_path`` are trusted as resolved by the
          caller/scanner when opening ``root_path``.
        - Concurrent renames of already-opened directory handles stay bound to the
          original directory object; final path validation via
          ``GetFinalPathNameByHandleW`` detects directory-rename mismatches before
          any bytes are read.
        - Extended ``\\\\?\\`` input paths, ``\\\\?\\Volume{GUID}\\`` paths,
          ``SUBST`` drive mappings, and volume/drive aliases that normalize
          differently under ``GetFinalPathNameByHandleW`` or ``Path.resolve()``
          are unsupported and fail closed (``UnsafeFileError``).
        - Unsupported filesystems/drivers that reject ``GetFileInformationByHandleEx``,
          ``GetFinalPathNameByHandleW``, or ``NtCreateFile`` fail closed.
    """
    if root_path is None:
        raise ValueError("root_path is required on Windows for handle-relative safe file opening.")

    resolved_root = Path(root_path).expanduser().resolve(strict=False)
    abs_path = Path(os.path.abspath(os.path.normpath(str(path.expanduser()))))
    if not abs_path.is_relative_to(resolved_root):
        raise UnsafeFileError(f"Path {abs_path} is outside root_path {resolved_root}.")

    rel_parts = abs_path.relative_to(resolved_root).parts
    if not rel_parts:
        raise IsADirectoryError(f"Path is the root directory, not a file: {abs_path}")

    if _is_path_link_or_junction(abs_path):
        raise SymlinkOrReparsePointError(
            f"Refusing to follow symbolic link or Windows junction: {abs_path}"
        )

    cur_handle: int | None = None
    leaf_handle: int | None = None
    try:
        root_handle = _kernel32.CreateFileW(
            str(resolved_root),
            _DIR_TRAVERSE_ACCESS,
            _SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OPEN_REPARSE_POINT | _FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if not root_handle or root_handle == _INVALID_HANDLE_VALUE:
            raise ctypes.WinError(ctypes.get_last_error())
        cur_handle = int(root_handle)

        _validate_windows_handle_attributes(cur_handle, resolved_root, expect_directory=True)

        running_path = resolved_root
        for part in rel_parts[:-1]:
            running_path = running_path / part
            next_handle = _nt_open_relative(
                cur_handle,
                part,
                running_path,
                is_directory=True,
            )
            prev_handle = cur_handle
            cur_handle = next_handle
            _close_handle_safe(prev_handle)
            _validate_windows_handle_attributes(cur_handle, running_path, expect_directory=True)

        leaf_handle = _nt_open_relative(
            cur_handle,
            rel_parts[-1],
            abs_path,
            is_directory=False,
        )
        prev_handle = cur_handle
        cur_handle = None
        _close_handle_safe(prev_handle)

        _validate_windows_handle_attributes(leaf_handle, abs_path, expect_directory=False)
        _validate_windows_disk_file_type(leaf_handle, abs_path)
        _validate_windows_final_path(leaf_handle, abs_path, resolved_root)

        fd = _msvcrt.open_osfhandle(leaf_handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        leaf_handle = None
        return fd
    finally:
        if cur_handle is not None:
            _close_handle_safe(cur_handle)
        if leaf_handle is not None:
            _close_handle_safe(leaf_handle)


def _open_no_follow_posix(path: Path, *, root_path: Path | None = None) -> int:
    """Open ``path`` on POSIX using ``O_NOFOLLOW``, failing closed if unsupported."""
    if path.is_symlink():
        raise SymlinkOrReparsePointError(f"Refusing to follow symbolic link: {path}")
    _verify_intermediate_directories_posix(path, root_path)

    o_nofollow = getattr(os, "O_NOFOLLOW", None)
    if o_nofollow is None:
        raise UnsafeFileError("OS lacks O_NOFOLLOW; cannot guarantee symlink-safe file open.")

    try:
        return os.open(path, os.O_RDONLY | o_nofollow)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SymlinkOrReparsePointError(f"Refusing to follow symbolic link: {path}") from exc
        raise


def _open_safe_readonly_fd(path: Path, *, root_path: Path | None = None) -> int:
    """Open a regular non-link file read-only without following symlinks or junctions."""
    if sys.platform == "win32":
        return _open_no_follow_windows(path, root_path=root_path)
    return _open_no_follow_posix(path, root_path=root_path)


def _read_chunk_at_most(fd: int, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        data = os.read(fd, remaining)
        if not data:
            break
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks)


class FileHasher:
    """Read-only streaming SHA-256 hasher with snapshot and link-safety verification."""

    def __init__(
        self,
        *,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        partial_chunk_size: int = DEFAULT_PARTIAL_CHUNK_SIZE,
    ) -> None:
        if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 1:
            raise ValueError("chunk_size must be a positive integer.")
        if (
            isinstance(partial_chunk_size, bool)
            or not isinstance(partial_chunk_size, int)
            or partial_chunk_size < 1
        ):
            raise ValueError("partial_chunk_size must be a positive integer.")

        self._chunk_size = chunk_size
        self._partial_chunk_size = partial_chunk_size

    @property
    def chunk_size(self) -> int:
        """Return streaming buffer size in bytes."""
        return self._chunk_size

    @property
    def partial_chunk_size(self) -> int:
        """Return head/tail byte window size used for partial hashing."""
        return self._partial_chunk_size

    def verify_metadata(
        self,
        path: str | Path,
        *,
        expected_size: int | None = None,
        expected_modified_at: datetime | None = None,
        require_modified_at: bool = False,
        root_path: Path | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> FileHashResult | None:
        """Safely open ``path`` and verify regular-file, snapshot, and physical identity."""
        return self._inspect_or_hash(
            Path(path),
            mode="verify_only",
            expected_size=expected_size,
            expected_modified_at=expected_modified_at,
            require_modified_at=require_modified_at,
            root_path=root_path,
            cancellation_token=cancellation_token,
        )

    def hash_partial(
        self,
        path: str | Path,
        *,
        expected_size: int | None = None,
        expected_modified_at: datetime | None = None,
        require_modified_at: bool = False,
        root_path: Path | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> FileHashResult | None:
        """Compute a partial SHA-256 over head and tail chunks, or ``None`` if cancelled."""
        return self._inspect_or_hash(
            Path(path),
            mode="partial",
            expected_size=expected_size,
            expected_modified_at=expected_modified_at,
            require_modified_at=require_modified_at,
            root_path=root_path,
            cancellation_token=cancellation_token,
        )

    def hash_full(
        self,
        path: str | Path,
        *,
        expected_size: int | None = None,
        expected_modified_at: datetime | None = None,
        require_modified_at: bool = False,
        root_path: Path | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> FileHashResult | None:
        """Compute full streaming SHA-256 of ``path``, or ``None`` if cancelled."""
        return self._inspect_or_hash(
            Path(path),
            mode="full",
            expected_size=expected_size,
            expected_modified_at=expected_modified_at,
            require_modified_at=require_modified_at,
            root_path=root_path,
            cancellation_token=cancellation_token,
        )

    def _inspect_or_hash(
        self,
        path: Path,
        *,
        mode: str,
        expected_size: int | None,
        expected_modified_at: datetime | None,
        require_modified_at: bool,
        root_path: Path | None,
        cancellation_token: CancellationToken | None,
    ) -> FileHashResult | None:
        if cancellation_token is not None and cancellation_token.is_cancelled:
            return None

        if require_modified_at and expected_modified_at is None:
            raise SnapshotMismatchError(
                f"Snapshot modified_at is NULL for {path}; cannot validate freshness."
            )

        fd = _open_safe_readonly_fd(path, root_path=root_path)
        try:
            pre_stat = os.fstat(fd)
            if not stat.S_ISREG(pre_stat.st_mode):
                raise UnsafeFileError(f"Path is not a regular file: {path}")

            if expected_size is not None and pre_stat.st_size != expected_size:
                raise SnapshotMismatchError(
                    f"File size changed since scan for {path}: "
                    f"expected {expected_size}, observed {pre_stat.st_size}."
                )

            live_modified_at = datetime.fromtimestamp(pre_stat.st_mtime, tz=UTC)
            if expected_modified_at is not None:
                expected_utc = _normalize_utc(expected_modified_at)
                if live_modified_at != expected_utc:
                    raise SnapshotMismatchError(
                        f"File modified_at changed since scan for {path}: "
                        f"expected {expected_utc.isoformat()}, "
                        f"observed {live_modified_at.isoformat()}."
                    )

            digest_value = ""
            bytes_read = 0

            if mode == "full":
                digest_obj = hashlib.sha256()
                while True:
                    if cancellation_token is not None and cancellation_token.is_cancelled:
                        return None
                    chunk = os.read(fd, self._chunk_size)
                    if not chunk:
                        break
                    digest_obj.update(chunk)
                    bytes_read += len(chunk)
                digest_value = digest_obj.hexdigest()
            elif mode == "partial":
                digest_obj = hashlib.sha256()
                digest_obj.update(pre_stat.st_size.to_bytes(8, "big", signed=False))
                head = _read_chunk_at_most(fd, self._partial_chunk_size)
                digest_obj.update(head)
                bytes_read += len(head)

                if cancellation_token is not None and cancellation_token.is_cancelled:
                    return None

                if pre_stat.st_size > self._partial_chunk_size:
                    tail_offset = max(0, pre_stat.st_size - self._partial_chunk_size)
                    os.lseek(fd, tail_offset, os.SEEK_SET)
                    tail = _read_chunk_at_most(fd, self._partial_chunk_size)
                    digest_obj.update(tail)
                    bytes_read += len(tail)
                digest_value = digest_obj.hexdigest()

            if mode != "verify_only":
                post_stat = os.fstat(fd)
                if (
                    post_stat.st_size != pre_stat.st_size
                    or post_stat.st_mtime_ns != pre_stat.st_mtime_ns
                ):
                    raise FileModifiedDuringHashError(
                        f"File metadata changed during hashing: {path}"
                    )
                if mode == "full" and bytes_read != pre_stat.st_size:
                    raise FileModifiedDuringHashError(
                        f"File size changed while reading ({bytes_read} != {pre_stat.st_size}): "
                        f"{path}"
                    )

            st_dev = int(pre_stat.st_dev)
            st_ino = int(pre_stat.st_ino)
            st_nlink = int(pre_stat.st_nlink)
            identity_known = st_dev != 0 and st_ino != 0

            return FileHashResult(
                digest=digest_value,
                size_bytes=int(pre_stat.st_size),
                modified_at=live_modified_at,
                mtime_ns=int(pre_stat.st_mtime_ns),
                device_id=st_dev if identity_known else None,
                inode=st_ino if identity_known else None,
                nlink=st_nlink,
                physical_identity_known=identity_known,
                bytes_read=bytes_read,
            )
        finally:
            os.close(fd)
