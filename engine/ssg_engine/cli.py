"""Command-line entry point for the Smart Storage Guardian read-only scanner."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Sequence

from ssg_engine.core.models import CancellationToken, ScanResult
from ssg_engine.scanner.file_scanner import FileScanner


def format_bytes(size_bytes: int) -> str:
    """Format a byte count into a human-readable IEC-style size string."""
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    value = float(size_bytes)
    for unit in units[:-1]:
        if value < 1024.0:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} {units[-1]}"


def _write_stdout(text: str) -> None:
    """Print text safely to stdout even on legacy Windows console encodings."""
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding and encoding.lower() != "utf-8":
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError, ValueError):
                reconfigure(encoding="utf-8", errors="replace")

    try:
        print(text)
    except UnicodeEncodeError:
        fallback_encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        safe_text = text.encode(fallback_encoding, errors="replace").decode(fallback_encoding)
        print(safe_text)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for ``ssg-scan``."""
    parser = argparse.ArgumentParser(
        prog="ssg-scan",
        description="Smart Storage Guardian — read-only local directory scanner.",
    )
    parser.add_argument(
        "path",
        type=str,
        help="Target directory path to scan.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Emit the full scan result as formatted JSON.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Maximum number of sample files to display in text mode (default: 10, 0 for none).",
    )
    return parser


def _render_text_summary(result: ScanResult, *, limit: int) -> str:
    """Format a human-readable summary of ``ScanResult``."""
    lines = [
        "Smart Storage Guardian — Scan Summary",
        f"Root Path        : {result.root_path}",
        f"Total Files      : {result.total_files}",
        f"Total Folders    : {result.total_folders}",
        f"Total Size       : {format_bytes(result.total_size_bytes)} ({result.total_size_bytes} B)",
        f"Skipped Links    : {result.skipped_symlinks}",
        f"Errors           : {len(result.errors)}",
        f"Cancelled        : {result.cancelled}",
        f"Duration         : {result.duration_seconds:.4f}s",
    ]

    if limit > 0 and result.files:
        shown = result.files[:limit]
        lines.append("")
        lines.append(f"Sample Files (showing {len(shown)} of {result.total_files}):")
        for entry in shown:
            ext_label = entry.extension if entry.extension else "<none>"
            lines.append(
                f"  - {entry.name} | {format_bytes(entry.size_bytes)} | "
                f"ext={ext_label} | {entry.path}"
            )

    if result.errors:
        lines.append("")
        lines.append("Scan Errors:")
        for err in result.errors:
            lines.append(f"  - [{err.error_type}] {err.path}: {err.message}")

    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the Smart Storage Guardian CLI and return an exit status code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.limit < 0:
        parser.error("--limit must be zero or a positive integer")

    token = CancellationToken()
    scanner = FileScanner()

    try:
        result = scanner.scan(args.path, cancellation_token=token)
    except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        token.cancel()
        print("Scan interrupted by user.", file=sys.stderr)
        return 130

    if args.output_json:
        _write_stdout(json.dumps(result.to_dict(), indent=2))
    else:
        _write_stdout(_render_text_summary(result, limit=args.limit))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
