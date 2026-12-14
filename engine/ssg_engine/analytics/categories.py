"""Configurable storage category mappings for file extensions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

STORAGE_CATEGORIES: Final[tuple[str, ...]] = (
    "Images",
    "Videos",
    "Audio",
    "Documents",
    "Archives",
    "Applications",
    "Code",
    "Other",
)

DEFAULT_CATEGORY_EXTENSIONS: Final[dict[str, frozenset[str]]] = {
    "Images": frozenset(
        {
            ".jpg",
            ".jpeg",
            ".png",
            ".gif",
            ".bmp",
            ".webp",
            ".svg",
            ".tif",
            ".tiff",
            ".ico",
            ".heic",
            ".raw",
            ".avif",
        }
    ),
    "Videos": frozenset(
        {
            ".mp4",
            ".mkv",
            ".avi",
            ".mov",
            ".wmv",
            ".flv",
            ".webm",
            ".m4v",
            ".mpeg",
            ".mpg",
        }
    ),
    "Audio": frozenset(
        {
            ".mp3",
            ".wav",
            ".flac",
            ".aac",
            ".ogg",
            ".m4a",
            ".wma",
            ".opus",
            ".aiff",
        }
    ),
    "Documents": frozenset(
        {
            ".pdf",
            ".doc",
            ".docx",
            ".xls",
            ".xlsx",
            ".ppt",
            ".pptx",
            ".txt",
            ".md",
            ".rtf",
            ".csv",
            ".odt",
            ".ods",
            ".odp",
            ".epub",
        }
    ),
    "Archives": frozenset(
        {
            ".zip",
            ".rar",
            ".7z",
            ".tar",
            ".gz",
            ".bz2",
            ".xz",
            ".zst",
            ".iso",
            ".cab",
        }
    ),
    "Applications": frozenset(
        {
            ".exe",
            ".msi",
            ".msix",
            ".appx",
            ".bat",
            ".cmd",
            ".ps1",
            ".app",
            ".dmg",
            ".deb",
            ".rpm",
            ".apk",
            ".dll",
            ".so",
        }
    ),
    "Code": frozenset(
        {
            ".py",
            ".pyi",
            ".js",
            ".jsx",
            ".ts",
            ".tsx",
            ".java",
            ".c",
            ".cpp",
            ".h",
            ".hpp",
            ".cs",
            ".go",
            ".rs",
            ".rb",
            ".php",
            ".swift",
            ".kt",
            ".sql",
            ".html",
            ".css",
            ".scss",
            ".json",
            ".yaml",
            ".yml",
            ".toml",
            ".xml",
            ".sh",
        }
    ),
}


def _normalize_extension(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


class CategoryMapper:
    """Maps file extensions into configurable storage categories with ``Other`` fallback."""

    def __init__(
        self,
        category_extensions: Mapping[str, Iterable[str]] | None = None,
    ) -> None:
        source = DEFAULT_CATEGORY_EXTENSIONS if category_extensions is None else category_extensions
        valid_categories = set(STORAGE_CATEGORIES)
        ext_to_category: dict[str, str] = {}

        for category, extensions in source.items():
            if category not in valid_categories:
                raise ValueError(
                    f"Unknown storage category {category!r}; expected one of {STORAGE_CATEGORIES}."
                )
            if category == "Other":
                continue
            for raw_ext in extensions:
                normalized = _normalize_extension(raw_ext)
                if not normalized:
                    continue
                existing = ext_to_category.get(normalized)
                if existing is not None and existing != category:
                    raise ValueError(
                        f"Extension {normalized!r} is mapped to multiple categories: "
                        f"{existing!r} and {category!r}."
                    )
                ext_to_category[normalized] = category

        self._ext_to_category = ext_to_category

    def classify(self, extension: str) -> str:
        """Return the storage category for ``extension``, defaulting to ``'Other'``."""
        normalized = _normalize_extension(extension)
        if not normalized:
            return "Other"
        return self._ext_to_category.get(normalized, "Other")
