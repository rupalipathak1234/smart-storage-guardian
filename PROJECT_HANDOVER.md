# Smart Storage Guardian — Project Handover Document

> **Handover Date:** 2026-12-22\
> **Repository:** `https://github.com/rupalipathak1234/smart-storage-guardian`\
> **Project root:** repository directory (`.`)\
> **Branch / HEAD:** `main` at `4834196` (`4834196ab05316ba659b21c010478d4cd15778b6`) — `origin/main` synchronized\
> **Uncommitted Local Work:** Phase 7B (`frontend/` — 35 untracked files + `.gitignore` `+8` lines)\
> **Evidence Convention:** Throughout this document, **`[VERIFIED]`** denotes facts confirmed directly from repository files or command outputs during this project; **`[PLANNED]`** denotes approved target architecture not yet implemented; **`[ASSUMPTION / OPEN]`** denotes items not yet finalized or verified.

---

## 1. Project Overview and Objectives

**Smart Storage Guardian** is a privacy-first, offline Windows desktop storage analysis application (`README.md`: *"Privacy-first intelligent desktop storage manager"*).

### Primary Objectives `[VERIFIED]`
- Inspect user-selected local directories strictly **read-only** without modifying, moving, renaming, or deleting user files.
- Persist scan snapshots locally in SQLite (per-user local app data directory) for historical analytics and session comparison.
- Provide deterministic, explainable analytics (file extensions, categories, largest files, direct vs. recursive folder sizes, modification-age distribution).
- Detect exact duplicate files safely (size grouping -> partial hash -> full streaming SHA-256) with Windows reparse-point safety and conservative hard-link accounting.
- Produce explainable, review-only storage recommendations separating **Priority** (review importance), **Confidence** (evidence reliability), and **Potential Recoverable Bytes** (conservative estimate, `None` when unreliable).
- Present diagnostics in a modern dark-themed Windows desktop utility (React + TypeScript + Vite UI hosted in Tauri 2 `[PLANNED]`).

### Non-Goals / Explicitly Excluded Features `[VERIFIED]`
Across Phases 1–7B, the following were explicitly forbidden and remain **not implemented**:
- Automatic or manual file deletion, moving, renaming, or cleanup execution.
- Modifying scanned file contents or metadata.
- Continuous background scanning or scheduling.
- Cloud uploads, external AI APIs, or telemetry.
- Localhost HTTP backend servers (`127.0.0.1:PORT`).
- Direct filesystem access or Node.js `fs` access from React / WebView.

---

## 2. Complete Project Requirements

### Backend Requirements (Phases 1–6) `[VERIFIED — Implemented]`
1. **File Scanner (Phase 1):**
   - Accept user-provided directory path; reject empty/whitespace paths, missing paths, and non-directories.
   - Recursive iterative traversal using `os.scandir` without reading file contents.
   - Collect `name`, `path`, `extension` (lowercased), `size_bytes`, `created_at`, `modified_at` (nullable on invalid Windows timestamps), and `accessed_at`.
   - Track `total_files`, `total_folders`, `total_size_bytes`, `skipped_symlinks`, non-fatal `errors`, `cancelled`, and `duration_seconds`.
   - Skip symbolic links and Windows junctions (with defensive re-check on queued subdirectories).
   - Cooperative cancellation via thread-safe `CancellationToken`.
   - Windows console-safe UTF-8 CLI output with `--json` and `--limit`.
2. **SQLite Database Foundation (Phase 2):**
   - Normalized SQLite schema using Python stdlib `sqlite3` (no SQLAlchemy/ORM).
   - Atomic versioned migrations with `schema_migrations` and `PRAGMA user_version` consistency checks; reject unsupported newer schema versions and name mismatches.
   - Single in-process writer serialized via `threading.RLock`; nested transactions via SQLite `SAVEPOINT`s; read-only contexts enforcing `PRAGMA query_only = ON`.
   - Foreign key enforcement (`PRAGMA foreign_keys = ON`) with `ON DELETE CASCADE`.
   - Reject `:memory:` paths and database paths inside `ssg_engine` package source; default to per-user local app data.
   - Parameterized SQL queries throughout.
   - Conservative provisional identity `(path, size_bytes, modified_at)` in `files`, while preserving exact per-scan observations in `scan_file_records`.
3. **Scanner + Database Integration (Phase 3):**
   - `ScanService` orchestrating: validate root -> create `running` session (Txn 1) -> run `FileScanner` with **no** open DB transaction -> batch-persist `files` and `scan_file_records` + finalize status (Txn 2 atomic).
   - Distinguish `cancelled_during_scan` from `cancelled_during_persistence`; persistence cancellation rolls back all batches.
   - Re-check cancellation on zero-file scans and after final batch prior to commit.
   - Preserve primary exception on recovery failure and bound stored `error_message` length (`500` chars).
   - Distinguish discovered vs. persisted file/byte counts in `ScanReport`.
4. **Storage Analytics Engine (Phase 4):**
   - Extension stats (including no-extension and uncommon extensions).
   - Largest N files with configurable limit.
   - Folder storage analytics keeping disjoint `direct_*` metrics separate from non-additive subtree `recursive_*` metrics.
   - Age-based buckets (`0-<30d`, `30-<90d`, `90-<180d`, `180-<365d`, `365d+`) computed strictly from `observed_modified_at` (never `observed_accessed_at`).
   - Configurable storage categories: `Images`, `Videos`, `Audio`, `Documents`, `Archives`, `Applications`, `Code`, `Other`.
   - Historical session comparison raising `AmbiguousPathError` on duplicate `observed_path` rows.
   - Runtime SQLite compatibility fallbacks for `FULL OUTER JOIN` (`>= 3.39.0`) and `unixepoch(..., 'subsec')` (`>= 3.42.0` -> `julianday()`).
5. **Duplicate File Detection Engine (Phase 5):**
   - Read-only candidate query from a **completed** scan session (reject `running`, `cancelled`, `failed`).
   - Empty files excluded by default (`min_file_size_bytes=1`, configurable to `0`).
   - Pipeline: size grouping in SQLite -> partial SHA-256 (`uint64_be(size) || first 64 KiB || last 64 KiB`, skipped for files `<= 128 KiB`) -> full streaming SHA-256 (`256 KiB` chunks).
   - Single-threaded sequential hashing with `CancellationToken` returning partial report (`cancelled=True`).
   - No persisted hashes / no schema migrations.
   - Snapshot validation (live size & UTC `modified_at`; reject `NULL` snapshot timestamps) and pre/post-hash `fstat` check.
   - Windows handle-relative no-follow opening via `CreateFileW` + `NtCreateFile` (`RootDirectory` chaining, `FILE_OPEN_REPARSE_POINT`, `GetFileInformationByHandleEx`, `GetFileType`, `GetFinalPathNameByHandleW` before reading bytes, UTF-16LE byte-length check `<= 0xFFFC`).
   - Mandatory `root_path` on Windows; fail closed on outside-root paths, unsupported APIs, and extended/alias paths.
   - Separate `hard_link_only_groups` from `duplicate_groups`; merge physical copies only when `(st_dev, st_ino)` are nonzero and `st_nlink > 1`; revalidate Stage 3 hard-link aliases via `verify_metadata()` without rehashing content.
6. **Storage Recommendations Engine (Phase 6):**
   - Five deterministic rule categories: `LARGE_FILES`, `OLD_FILES`, `DUPLICATE_FILES`, `STORAGE_HEAVY_CATEGORIES`, `STORAGE_HEAVY_FOLDERS`.
   - Strictly separate `priority` (`low`, `medium`, `high` — review importance), `confidence` (`low`, `medium`, `high`), and `estimated_recoverable_bytes` (`None` for non-duplicates and unknown-physical-identity duplicates).
   - Never sum overlapping category totals or parent/child recursive folder sizes into a combined recovery total.
   - Return partial `RecommendationReport` with `cancelled: bool` and `duplicate_detection_complete: bool` on cancellation (pre-cancel, mid-analytics even when `include_duplicates=False`, between analytics and duplicates, or mid-`DuplicateDetector.detect()`).
   - Review-oriented phrasing (`"Review..."`, `"Consider whether..."`), never `"safe to delete"`.
   - Optional injection of precomputed `DuplicateDetectionReport` (validating matching `scan_session_id`).

### Desktop Application Requirements (Phase 7) `[VERIFIED — Partially Implemented]`
- **Phase 7A `[VERIFIED]`:** Environment, hardware, git integrity, security, and integration audit.
- **Phase 7B `[VERIFIED — Uncommitted]`:** Frontend foundation in `frontend/` (React, TypeScript, Vite, Tailwind CSS v4, Lucide icons) with mock adapter, 8 pages, reusable dark-theme UI primitives, and zero direct filesystem access.
- **Phase 7C `[PLANNED]`:** Tauri 2 + Rust foundation (`src-tauri/`), least-privilege capabilities (`dialog:allow-open` only; no raw `fs` or `shell` in WebView), native folder picker.
- **Phase 7D `[PLANNED]`:** Python sidecar integration via NDJSON over `stdin`/`stdout` (`stderr` strictly for logs), packaged via PyInstaller (`externalBin`) for release builds with dev-mode `.venv` Python fallback.
- **Phase 7E `[PLANNED]`:** Connect React UI to live Rust `invoke()` commands and streaming progress events for end-to-end desktop workflow.

---

## 3. Technology Stack and Architecture

### Verified Current Stack `[VERIFIED]`
| Layer | Technology | Version / Notes |
| :--- | :--- | :--- |
| **Python Engine** | Python (stdlib only) | `3.13.15` (`requires-python = ">=3.13"`, `dependencies = []`) |
| **Database** | SQLite (`sqlite3` stdlib) | WAL mode, FK enforcement, versioned migrations (`v1`) |
| **Python Tooling** | `pytest`, `ruff` | `pytest 9.2.0`, `ruff 0.17.7` (line length `100`, target `py313`) |
| **Frontend Runtime** | React, React DOM | `^19.1.0` |
| **Frontend Build** | Vite, `@vitejs/plugin-react` | `vite` `^7.3.8` (`7.3.8` resolved), `@vitejs/plugin-react` `^4.4.1` (`4.7.0` resolved) |
| **Styling** | Tailwind CSS v4, `@tailwindcss/vite` | `^4.1.5` (`4.3.5` plugin resolved), `clsx` `^2.1.1`, `tailwind-merge` `^3.3.0` |
| **Icons** | `lucide-react` | `^0.511.0` |
| **TypeScript** | `typescript`, `@types/react`, `@types/react-dom`, `@types/node` | `~5.8.3`, `^19.1.2`, `^19.1.2`, `^26.6.12` |
| **Frontend Linting** | ESLint, `typescript-eslint`, React hooks/refresh plugins | `eslint ^9.25.1` (`9.39.5` resolved — see Known Issues), `globals ^15.14.0` |
| **Host OS / Node** | Windows 11 | Node.js `v24.15.0`, npm `11.12.1`, Git `2.53.0.windows.1`, WebView2 `158.0.4370.61` |

### Target Desktop Architecture `[PLANNED]`
```text
React + TypeScript + Vite (WebView2)
        │  typed Tauri invoke() / events (NO fs, NO shell, NO HTTP)
        ▼
Tauri 2 Rust Host (src-tauri/)
  • Owns native folder picker (tauri-plugin-dialog)
  • Validates inputs & manages single child sidecar lifecycle
  • Closes stdin / terminates sidecar cleanly on RunEvent::Exit
        │  NDJSON over stdin/stdout (logs isolated to stderr)
        ▼
Python Engine Sidecar (ssg_engine/sidecar.py, PyInstaller exe in release)
  • ScanService, StorageAnalyticsEngine, DuplicateDetector, StorageRecommendationEngine
  • Strictly read-only filesystem access; SQLite in %LOCALAPPDATA%\SmartStorageGuardian\ssg.db
```

---

## 4. Folder Structure and Important Files

### Current Repository Structure `[VERIFIED]`
```text
smart-storage-guardian/
├── .gitignore                        # Modified (+8 lines for frontend build/node_modules)
├── LICENSE
├── README.md                         # Minimal 2-line title/tagline
├── PROJECT_HANDOVER.md               # This handover document
├── engine/                           # COMMITTED (Phases 1–6) — pure Python 3.13
│   ├── pyproject.toml                # Package metadata, ssg-scan script, pytest/ruff config
│   ├── ssg_engine/
│   │   ├── __init__.py               # Exports Phase 1 & Phase 3 symbols (__version__ = "0.1.0")
│   │   ├── cli.py                    # ssg-scan CLI (Phase 1 FileScanner only; --json, --limit)
│   │   ├── core/
│   │   │   ├── __init__.py
│   │   │   └── models.py             # FileEntry, ScanError, ScanResult, CancellationToken
│   │   ├── scanner/
│   │   │   ├── __init__.py
│   │   │   └── file_scanner.py       # FileScanner, scan_directory (os.scandir, no-follow)
│   │   ├── db/
│   │   │   ├── __init__.py
│   │   │   ├── exceptions.py         # DatabaseError, DatabaseClosedError, MigrationError, IntegrityConstraintError
│   │   │   ├── manager.py            # DatabaseManager (RLock, WAL, read_connection, SAVEPOINTs)
│   │   │   ├── migrations.py         # MIGRATION_V1_STATEMENTS, MigrationRunner
│   │   │   ├── models.py             # MigrationRecord, ScanSessionRecord, FileRecord, ScanFileRecord, UTC helpers
│   │   │   ├── paths.py              # get_default_database_path, normalize_fs_path, resolve_database_path
│   │   │   └── repositories/
│   │   │       ├── __init__.py
│   │   │       ├── _base.py          # require_active_transaction, execute_write
│   │   │       ├── files.py          # FilesRepository (provisional resolution & batch insert)
│   │   │       ├── scan_file_records.py  # ScanFileRecordsRepository
│   │   │       └── scan_sessions.py  # ScanSessionsRepository (create, complete, get_by_id, list_recent)
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   └── scan_service.py       # ScanService, ScanReport
│   │   ├── analytics/
│   │   │   ├── __init__.py
│   │   │   ├── categories.py         # STORAGE_CATEGORIES, DEFAULT_CATEGORY_EXTENSIONS, CategoryMapper
│   │   │   ├── engine.py             # StorageAnalyticsEngine, DEFAULT_AGE_THRESHOLDS_DAYS
│   │   │   ├── models.py             # Analytics dataclasses, SessionNotFoundError, AmbiguousPathError
│   │   │   └── queries.py            # Parameterized SQLite queries + SQLite version compat checks
│   │   ├── duplicates/
│   │   │   ├── __init__.py
│   │   │   ├── detector.py           # DuplicateDetector (3-stage pipeline, alias revalidation)
│   │   │   ├── hasher.py             # FileHasher, Windows NtCreateFile handle-relative traversal, POSIX O_NOFOLLOW
│   │   │   ├── models.py             # DuplicateDetectionReport, DuplicateGroup, DuplicateFileEntry, IncompleteSessionError
│   │   │   └── queries.py            # fetch_completed_session, size-bucket & candidate SQL queries
│   │   └── recommendations/
│   │       ├── __init__.py
│   │       ├── engine.py             # StorageRecommendationEngine (5 deterministic rules, overlap & cancel handling)
│   │       ├── models.py             # Enums, RecommendationConfig, Evidence, Recommendation, RecommendationReport
│   │       └── queries.py            # fetch_completed_session_summary, query_old_files
│   └── tests/
│       ├── test_file_scanner.py      # Phase 1 tests (16 tests)
│       ├── test_database.py          # Phase 2 tests (20 tests)
│       ├── test_scan_service.py      # Phase 3 tests (18 tests)
│       ├── test_analytics.py         # Phase 4 tests (13 tests)
│       ├── test_duplicate_detection.py # Phase 5 tests (18 tests)
│       └── test_recommendations.py   # Phase 6 tests (9 tests)
└── frontend/                         # UNCOMMITTED (Phase 7B — 35 untracked files)
    ├── eslint.config.js
    ├── index.html
    ├── package.json
    ├── package-lock.json
    ├── tsconfig.json
    ├── tsconfig.app.json
    ├── tsconfig.node.json
    ├── vite.config.ts
    └── src/
        ├── App.tsx                   # State-based navigation shell over 8 pages
        ├── main.tsx                  # React root mount
        ├── index.css                 # Tailwind v4 (@import "tailwindcss") + dark theme CSS
        ├── vite-env.d.ts             # Vite client type reference
        ├── api/
        │   ├── desktopClient.ts      # StorageGuardianClient interface (future Tauri IPC seam)
        │   └── mockAdapter.ts        # MockStorageGuardianClient (in-memory sample adapter)
        ├── data/
        │   └── sampleData.ts         # Clearly labeled sample snapshots & default thresholds
        ├── types/
        │   └── storage.ts            # TS models aligned to Python engine to_dict() schemas
        ├── utils/
        │   └── format.ts             # cn(), formatBytes, formatNumber, formatPercent, formatDateTime, formatDuration
        ├── components/
        │   ├── layout/
        │   │   ├── navigation.ts     # NAV_ITEMS definitions
        │   │   ├── Sidebar.tsx       # Left navigation rail + badges + Offline/Read-Only panel
        │   │   └── TopHeader.tsx     # Page title, active snapshot, Sample Data badge, New Scan button
        │   └── ui/
        │       ├── Badge.tsx
        │       ├── Button.tsx
        │       ├── Card.tsx
        │       ├── DemoBanner.tsx
        │       ├── Dialog.tsx
        │       ├── ProgressBar.tsx
        │       └── Table.tsx
        └── pages/
            ├── DashboardPage.tsx
            ├── ScanPage.tsx
            ├── AnalyticsPage.tsx
            ├── LargeFilesPage.tsx
            ├── DuplicatesPage.tsx
            ├── RecommendationsPage.tsx
            ├── ScanHistoryPage.tsx
            └── SettingsPage.tsx
```

### Planned Future Additions (Do Not Exist Yet) `[PLANNED]`
- `engine/ssg_engine/sidecar.py` — NDJSON `stdin`/`stdout` RPC loop (`stderr` logs).
- `src-tauri/` — Tauri 2 Rust host (`Cargo.toml`, `tauri.conf.json`, `capabilities/default.json`, `src/main.rs`, `src/lib.rs`, `src/sidecar.rs`, gitignored `binaries/*.exe`).
- `scripts/` — PyInstaller sidecar build script (e.g., `build-sidecar.ps1`).
- `build/` — PyInstaller build staging (already ignored by root `.gitignore`).
- `documentation/` — Threat model, IPC spec, packaging docs.

---

## 5. Features Already Implemented `[VERIFIED]`

### Committed & Pushed on `main` (Git History)
| Commit | Phase | Summary |
| :--- | :--- | :--- |
| `f653821` | Init | `Initial commit` |
| `fdf6f84` | Phase 1 | `feat: implement read-only Python file scanner` |
| `30b1cf6` | Phase 2 | `feat: implement SQLite database foundation` |
| `906d72e` | Phase 3 | `feat: integrate scanner with SQLite database` |
| `687f60f` | Phase 4 | `feat: implement storage analytics engine` |
| `8a341eb` | Phase 5 | `feat: implement duplicate detection engine` |
| `4834196` | Phase 6 | `feat: implement storage recommendations engine` |

- **Phase 1–6 Python Engine:** Complete, reviewed, audited, tested (**91 passed, 3 skipped**), and Ruff-clean (`All checks passed!`, `39 files already formatted`).
- **Phase 7A Environment & Architecture Audit:** Completed (hardware specs, toolchain audit, integration & security design).
- **Phase 7B Frontend Foundation (`frontend/` — locally implemented, uncommitted):** Complete 8-page React + TypeScript + Vite + Tailwind v4 UI shell, reusable dark-theme primitives, `StorageGuardianClient` abstraction, `MockStorageGuardianClient`, explicit `vite` direct `devDependency`, passing `npm ci`, `npm run typecheck`, `npm run lint`, and `npm run build`.

---

## 6. Partially Implemented Features `[VERIFIED]`

- **Desktop Frontend (`frontend/`):** Complete UI skeleton and interactive flows (navigation, search/filters, modals, simulated scan progress with `idle`/`running`/`completed`/`cancelled`/`failed`, snapshot switching, threshold form), **but** bound strictly to `MockStorageGuardianClient` in-memory sample data. Settings changes do not persist across reloads.
- **CLI Entry Point (`engine/ssg_engine/cli.py`):** Implements `ssg-scan` for Phase 1 `FileScanner` only; does **not** expose Phases 2–6 (SQLite persistence, analytics, duplicates, recommendations) or an NDJSON sidecar protocol.
- **Browser Smoke Testing:** Vite dev server responded `HTTP 200` on `/` and `/src/main.tsx` during an automated HTTP probe (`127.0.0.1:1429`), **but** no GUI/headless Chrome visual render or interactive UI test suite (e.g., Vitest/Playwright) has been run.

---

## 7. Pending Features and Development Tasks `[PLANNED]`

1. **Commit Phase 7B** (currently uncommitted on local `main`).
2. **Install Windows native build prerequisites** (MSVC C++ Build Tools + Windows SDK + Rustup/Cargo) before Phase 7C.
3. **Phase 7C — Tauri 2 & Rust Foundation:**
   - Initialize `src-tauri/` with Tauri 2 and local `@tauri-apps/cli` + `@tauri-apps/api`.
   - Configure minimal `src-tauri/capabilities/default.json` (`dialog:allow-open` only; no raw `fs` or `shell` permissions).
   - Configure strict CSP (`default-src 'self'`, `connect-src ipc: http://ipc.localhost`).
   - Implement starter typed Rust commands (`ping`, `select_scan_directory`, `get_app_status`).
4. **Phase 7D — Python Sidecar Integration:**
   - Implement `engine/ssg_engine/sidecar.py` (async/non-blocking NDJSON RPC over `stdin`/`stdout`, all logs to `stderr`, UTF-8 stdout, clean shutdown on stdin EOF, `CancellationToken` support).
   - Implement Rust process manager (`src-tauri/src/sidecar.rs`) with request correlation IDs, typed event forwarding, and `RunEvent::Exit` shutdown hook.
   - Add PyInstaller build script (`scripts/build-sidecar.ps1`) producing `ssg-engine-x86_64-pc-windows-msvc.exe` (benchmark `--onefile` vs. `--onedir` startup & AV behavior); keep dev-mode fallback to `engine\.venv\Scripts\python.exe -m ssg_engine.sidecar`.
5. **Phase 7E — First Working Desktop Dashboard:**
   - Implement `TauriStorageGuardianClient` implementing `StorageGuardianClient` in `frontend/src/api/`.
   - Wire real native folder picking, live scan progress & cancellation, persisted scan history, analytics, duplicate detection, and recommendations.
   - Persist user threshold settings locally (in SQLite or Tauri app config — `[ASSUMPTION / OPEN]`).
   - Add real desktop end-to-end verification against a temporary directory.

---

## 8. Existing Bugs and Known Issues `[VERIFIED]`

### Code & Behavioral Limitations (No Critical/High Bugs Open)
1. **Windows path compatibility (Phase 5 `duplicates/hasher.py`):** Extended `\\?\` input paths, `\\?\Volume{GUID}\` paths, `SUBST` drives, and drive/volume aliases that normalize differently under `GetFinalPathNameByHandleW` or `Path.resolve()` are unsupported and **fail closed** (`UnsafeFileError`).
2. **Non-streaming scanner memory (Phases 1 & 3):** `FileScanner.scan()` materializes all `FileEntry` items in `ScanResult.files` (`O(total_files)` memory). `ScanService` slices batches for DB writes (`O(batch_size)` extra overhead), not true streaming.
3. **Phase 1 Windows `os.scandir` TOCTOU window:** Queued subdirectories are re-checked for symlink/junction status before `os.scandir`, but a narrow race window remains because Python's `os.scandir` accepts a path rather than a reparse-safe directory handle.
4. **POSIX link-safety asymmetry (Phase 5 `duplicates/hasher.py`):** Windows uses handle-relative `NtCreateFile` (`RootDirectory` chaining), while POSIX uses path-based intermediate `is_symlink()` checks plus leaf `O_NOFOLLOW` (not `openat` directory-FD chaining).
5. **Provisional file identity (Phase 2 `files` table):** Matching on `(path, size_bytes, modified_at)` is heuristic only; in-place overwrites with identical size and `modified_at` appear unchanged, and moved/renamed files appear as removed + added.
6. **Concurrent directory renames above/inside `root_path` (Phase 5):** Ancestors above `root_path` are trusted as resolved; already-open directory handles stay bound to the original directory object until `GetFinalPathNameByHandleW` rejects mismatches before reading bytes.
7. **Unverified Phase 5/1 OS tests in this environment:** 3 tests skip due to Windows sandbox/privilege constraints (`test_real_symlink_refused_when_supported`, `test_hard_links_collapsed_accurately_for_physical_identity`, `test_scan_does_not_follow_real_symlinks_when_supported`). Windows junctions and NTFS hard-link collapsing in Phase 5 are tested primarily via mocks (`_FakeWin32Harness`, `_HardLinkSimHasher`, `_MutatingAliasHasher`). No real OS `_winapi.CreateJunction` test exists in `test_duplicate_detection.py`.

### Tooling, Repository & Host Machine Issues
8. **Missing native toolchain on current dev laptop:** `rustc`, `cargo`, MSVC `cl.exe` / Visual Studio Build Tools, Windows SDK, and Tauri CLI are **not installed** (Phase 7C is blocked until installed).
9. **Low free RAM / 2-core build pressure:** The development laptop has a dual-core processor and approximately 8 GB of RAM. Parallel Rust/Tauri/PyInstaller builds risk heavy paging unless background apps are closed and `CARGO_BUILD_JOBS=2` is set.
10. **Root `.gitignore` rule `lib/`:** Line 16 of `.gitignore` (from Python template) ignores **any** directory named `lib/` anywhere in the repo. Frontend utilities were intentionally placed in `frontend/src/utils/format.ts` instead of `src/lib/` to avoid modifying Python ignore rules.
11. **`eslint@9.39.5` deprecation notice:** `npm ci` emits `npm warn deprecated eslint@9.39.5: This version is no longer supported.` (ESLint 9 still passes cleanly with `0` errors / `0` warnings; upgrading to ESLint 10 is optional and unverified against `eslint-plugin-react-hooks@^5.2.0` / `typescript-eslint@^8.31.1`).
12. **Vite HTTP probe teardown quirk:** In Windows sandbox runs, inline Node `spawn` probes wrapping `vite.js` received `HTTP 200` on `/` and `/src/main.tsx`, then hung on inherited stdio pipe teardown until cancelled. Normal `npm run build` / `npm run dev` usage is unaffected.
13. **PyInstaller `--onefile` risk `[ASSUMPTION / OPEN]`:** Unsigned `--onefile` Windows executables unpack to `%TEMP%` and may trigger slow cold starts or Windows Defender heuristics; benchmark `--onefile` vs. `--onedir` in Phase 7D.

---

## 9. Database Schema and Integrations

### Engine & Connection Policy `[VERIFIED]`
- **Driver:** Python stdlib `sqlite3` (`isolation_level=None`, `check_same_thread=False`, `row_factory=sqlite3.Row`).
- **Default Path (`engine/ssg_engine/db/paths.py`):**
  - Windows: `%LOCALAPPDATA%\SmartStorageGuardian\ssg.db` (fallback: `~/AppData/Local/SmartStorageGuardian/ssg.db`)
  - macOS: `~/Library/Application Support/SmartStorageGuardian/ssg.db`
  - Linux/Other: `$XDG_DATA_HOME/smart-storage-guardian/ssg.db` (fallback: `~/.local/share/smart-storage-guardian/ssg.db`)
  - Explicit path allowed for dev/tests; rejects empty strings, `:memory:`, `file::memory:`, directories, and any path inside `ssg_engine/`.
- **PRAGMAs:**
  - On open: `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = <busy_timeout_ms>` (default `5000`).
  - On `initialize()` (once): `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`.
  - On `read_connection()`: `PRAGMA query_only = ON` (restored to `OFF` when depth returns to `0`).
  - Migrations keep `PRAGMA user_version` strictly synchronized with `MAX(schema_migrations.version)`.
- **Concurrency:** Single `threading.RLock` (`_lock`) serializes all connection access; nested `write_transaction()` calls use SQLite `SAVEPOINT`s (`ssg_sp_<depth>`). `write_transaction()` inside `read_connection()` raises `DatabaseError`.

### Schema Version 1 (`engine/ssg_engine/db/migrations.py`) `[VERIFIED]`

```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE scan_sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    root_path        TEXT NOT NULL,
    status           TEXT NOT NULL
        CHECK (status IN ('running', 'completed', 'cancelled', 'failed')),
    started_at       TEXT NOT NULL,
    completed_at     TEXT,
    total_files      INTEGER NOT NULL DEFAULT 0 CHECK (total_files >= 0),
    total_folders    INTEGER NOT NULL DEFAULT 0 CHECK (total_folders >= 0),
    total_size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (total_size_bytes >= 0),
    skipped_symlinks INTEGER NOT NULL DEFAULT 0 CHECK (skipped_symlinks >= 0),
    error_count      INTEGER NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    duration_seconds REAL NOT NULL DEFAULT 0.0 CHECK (duration_seconds >= 0.0),
    error_message    TEXT
);

CREATE TABLE files (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    path          TEXT NOT NULL,
    extension     TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL CHECK (size_bytes >= 0),
    created_at    TEXT,
    modified_at   TEXT,
    accessed_at   TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);

CREATE TABLE scan_file_records (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_session_id      INTEGER NOT NULL,
    file_id              INTEGER NOT NULL,
    observed_name        TEXT NOT NULL,
    observed_path        TEXT NOT NULL,
    observed_extension   TEXT NOT NULL,
    observed_size_bytes  INTEGER NOT NULL CHECK (observed_size_bytes >= 0),
    observed_created_at  TEXT,
    observed_modified_at TEXT,
    observed_accessed_at TEXT,
    recorded_at          TEXT NOT NULL,
    UNIQUE (scan_session_id, file_id),
    FOREIGN KEY (scan_session_id) REFERENCES scan_sessions(id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE INDEX idx_scan_sessions_started_at ON scan_sessions (started_at DESC);
CREATE INDEX idx_files_path ON files (path);
CREATE INDEX idx_files_extension ON files (extension);
CREATE INDEX idx_files_size_bytes ON files (size_bytes);
CREATE INDEX idx_scan_file_records_session ON scan_file_records (scan_session_id);
CREATE INDEX idx_scan_file_records_file ON scan_file_records (file_id);
CREATE INDEX idx_scan_file_records_session_path ON scan_file_records (scan_session_id, observed_path);
```

- **Timestamps:** Serialized as timezone-aware UTC ISO-8601 strings (`+00:00`) via `db/models.py:datetime_to_iso()`.
- **External Integrations:** None. No cloud databases, no ORMs, no external queues or caches.

---

## 10. API Endpoints and External Services

### HTTP Endpoints / External Services `[VERIFIED]`
- **HTTP REST/GraphQL/WebSocket endpoints:** **None.** (Architecture explicitly rejects localhost HTTP servers.)
- **Cloud APIs / AI APIs / Telemetry / Analytics SDKs:** **None.**

### Internal Interfaces `[VERIFIED]`
1. **CLI (`ssg-scan` via `engine/ssg_engine/cli.py`):**
   - `ssg-scan <path> [--json] [--limit N]` (Phase 1 `FileScanner` only; exit codes `0`, `1`, `130`).
2. **Python Public Services:**
   - `FileScanner.scan(root_path, *, cancellation_token=None) -> ScanResult`
   - `ScanService(db_manager, *, scanner=..., sessions_repo=..., files_repo=..., records_repo=..., batch_size=500).run_scan(root_path, *, cancellation_token=None) -> ScanReport`
   - `StorageAnalyticsEngine(db_manager, *, category_mapper=None)`:
     - `get_extension_stats(scan_session_id) -> list[ExtensionStat]`
     - `get_largest_files(scan_session_id, *, limit=20) -> list[LargestFileEntry]`
     - `get_folder_stats(scan_session_id, *, max_depth=None, limit=None) -> FolderStorageReport`
     - `get_age_analysis(scan_session_id, *, thresholds_days=(30, 90, 180, 365), reference_time=None) -> AgeAnalysisReport`
     - `get_category_stats(scan_session_id, *, category_mapper=None) -> list[CategoryStat]`
     - `compare_sessions(baseline_session_id, target_session_id, *, detail_limit=None) -> SessionComparisonReport`
   - `DuplicateDetector(db_manager, *, hasher=None, min_file_size_bytes=1).detect(scan_session_id, *, cancellation_token=None, progress_callback=None) -> DuplicateDetectionReport`
   - `FileHasher(chunk_size=262144, partial_chunk_size=65536)`: `verify_metadata(...)`, `hash_partial(...)`, `hash_full(...)` (`root_path` mandatory on Windows)
   - `StorageRecommendationEngine(db_manager, *, analytics_engine=None, duplicate_detector=None, default_config=None).recommend(scan_session_id, *, config=None, include_duplicates=True, duplicate_report=None, reference_time=None, cancellation_token=None) -> RecommendationReport`
3. **Frontend IPC Interface (`frontend/src/api/desktopClient.ts`):**
   - `StorageGuardianClient`: `getSampleDirectoryChoices()`, `listSessions()`, `getSessionSnapshot(sessionId)`, `runScan(options)`, `cancelActiveScan()`, `getSettings()`, `updateSettings(next)`.
   - Currently implemented only by `MockStorageGuardianClient` (`mockAdapter.ts`).
4. **Planned Tauri Rust Commands (`[PLANNED — Phase 7C/7D]`):**
   - `select_scan_directory`, `start_scan`, `cancel_operation`, `list_sessions`, `get_analytics`, `detect_duplicates`, `get_recommendations`, `get_app_status`.

---

## 11. Required Environment Variable Names

No secret keys, tokens, credentials, or `.env` files exist or are required `[VERIFIED]`.

### Referenced in Source Code `[VERIFIED]`
| Variable | File | Purpose |
| :--- | :--- | :--- |
| `LOCALAPPDATA` | `engine/ssg_engine/db/paths.py:19` | Windows base directory for default SQLite DB (`%LOCALAPPDATA%\SmartStorageGuardian\ssg.db`); falls back to `~/AppData/Local` if unset. |
| `XDG_DATA_HOME` | `engine/ssg_engine/db/paths.py:27` | POSIX/Linux base directory for default SQLite DB; falls back to `~/.local/share` if unset. |

### Optional Build-Time Recommendation `[PLANNED]`
| Variable | Purpose |
| :--- | :--- |
| `CARGO_BUILD_JOBS` | Set to `2` during Rust/Tauri builds on this 2-core / 8 GB RAM host to reduce peak linker memory usage. |

---

## 12. Installation, Setup, and Execution Instructions

### A. Python Engine (`engine/`) `[VERIFIED]`
```powershell
Set-Location .\engine

# Create venv if not already present (engine\.venv already exists with Python 3.13.15)
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# Run full test suite
.\.venv\Scripts\pytest.exe tests -v

# Run Ruff lint & formatting checks
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .

# Execute Phase 1 CLI scanner (read-only) on a safe test folder
.\.venv\Scripts\ssg-scan.exe "C:\path\to\test-folder" --limit 10
.\.venv\Scripts\ssg-scan.exe "C:\path\to\test-folder" --json
```

### B. Frontend (`frontend/`) `[VERIFIED]`
```powershell
Set-Location .\frontend

# Reproducible clean install
npm ci

# Type check, lint, and production build
npm run typecheck
npm run lint
npm run build

# Start Vite dev server (configured on port 1420, strictPort: true)
npm run dev
```

### C. Future Phase 7C Prerequisites (Not Yet Installed) `[PLANNED]`
1. Install **Visual Studio 2022 Build Tools** (`Desktop development with C++`, MSVC v143 + Windows 10/11 SDK — `~5–8 GB`).
2. Install **Rustup** (`x86_64-pc-windows-msvc` target — `~1.5–2.5 GB` toolchain + `~2–5 GB` build `target/`).
3. Close heavy background apps and set `$env:CARGO_BUILD_JOBS = "2"` before compiling Tauri/Rust.
4. Install local `@tauri-apps/cli` and `@tauri-apps/api` inside `frontend/` (and `PyInstaller` in a build env for Phase 7D).

---

## 13. UI/UX Requirements and Design Decisions `[VERIFIED]`

- **Aesthetic:** Professional dark charcoal/slate Windows desktop utility (`#0c0f14` canvas, `#10141c` chrome, `#13171f` cards, `#232934` hairline borders), restrained sky/emerald/amber/rose accents, `Segoe UI Variable` / `Cascadia Mono` typography, no flashy gradients.
- **Navigation:** Fixed left sidebar with 8 pages (`Dashboard`, `Scan`, `Storage Analytics`, `Large Files`, `Duplicates`, `Recommendations`, `Scan History`, `Settings`), accessible `aria-current="page"` and `focus-visible` outlines, top header showing active snapshot and `Sample Data` badge.
- **Honesty & Safety UX:**
  - `DemoBanner` prominently labels sample/mock data on every page.
  - Zero delete buttons or cleanup actions anywhere.
  - Review-only wording (`"Review..."`, `"Consider whether..."`); never `"safe to delete"`.
  - Folder usage explicitly separates `Direct Size` from non-additive `Recursive Subtree Size`.
  - Duplicates explicitly distinguish `Verified ID`, `Hard Links`, and `Uncertain Identity` (`Unverified (N/A)` rather than inventing savings).
  - Recommendations display `Priority`, `Confidence`, `Total Observed`, and `Potential recovery` separately (`N/A (None)` for non-duplicates and unknown physical IDs).
- **No Unnecessary Heavy Libraries:** Pure CSS bars instead of charting packages; state-based page routing instead of React Router.

---

## 14. Previous Technical Decisions and Their Reasons `[VERIFIED]`

| Decision | Reason |
| :--- | :--- |
| **Pure Python stdlib engine (`dependencies = []`)** | Minimizes supply-chain surface, simplifies PyInstaller bundling, keeps engine portable and fast to test. |
| **Conservative provisional file identity `(path, size, modified_at)`** | Avoids claiming reliable rename/overwrite detection without NTFS file IDs or hashes; preserves exact snapshots in `scan_file_records`. |
| **Atomic migrations + `PRAGMA user_version` validation + `SAVEPOINT` nesting** | Prevents half-applied migrations or dangling transactions; allows safe nested write transactions while rejecting writes inside `read_connection()`. |
| **Separate `ScanService` transaction phases (no DB lock during scan)** | Keeps SQLite unlocked while filesystem scanning runs; rolls back all persistence batches atomically on error or `cancelled_during_persistence`. |
| **Runtime SQLite compatibility fallbacks** | Handles SQLite `< 3.39.0` (`LEFT JOIN + UNION ALL` instead of `FULL OUTER JOIN`) and `< 3.42.0` (`julianday()` instead of `unixepoch(..., 'subsec')`). |
| **Windows `NtCreateFile` `RootDirectory` handle-relative traversal** | Eliminates intermediate-directory symlink/junction TOCTOU races between directory validation and file open; checks `GetFinalPathNameByHandleW` before reading bytes. |
| **UTF-16LE byte-length encoding (`len(component.encode("utf-16-le"))`)** | Fixed a real Windows bug where `len(component) * 2` truncated non-BMP emoji filenames/folders (`> 0xFFFF`) passed to `NtCreateFile`. |
| **Stage 3 hard-link alias `verify_metadata()` without rehashing** | Catches unlinked or replaced hard-link aliases between Stage 2 and Stage 3 without paying full-file re-read cost. |
| **`OLD_FILES` uses `observed_modified_at` only** | `accessed_at` is unreliable across Windows indexing/AV/backups; old `modified_at` does not prove a file is unused. |
| **Partial `RecommendationReport` on cancellation (`cancelled`, `duplicate_detection_complete`)** | Preserves already-computed analytics and verified partial duplicate results while explicitly preventing incomplete estimates from looking complete. |
| **NDJSON `stdin`/`stdout` + PyInstaller sidecar (vs. localhost HTTP)** | Zero open TCP ports, zero firewall prompts, pipe-bound shutdown lifecycle, native streaming progress + cancellation. |
| **Explicit `vite` in `frontend/package.json` `devDependencies`** | Avoided relying on transitive `vite` resolution from `@vitejs/plugin-react` / `@tailwindcss/vite`; verified with `npm ci`. |
| **`frontend/src/utils/format.ts` instead of `src/lib/`** | Avoided collision with root `.gitignore`'s Python `lib/` rule without weakening existing Python ignores. |

---

## 15. Recommended Next Steps in Priority Order

1. **Review & Commit Phase 7B** (explicitly stage `.gitignore` and the 35 files under `frontend/`, never `git add .`, verify clean tree and push if desired).
2. **Perform Manual Visual Browser Check of `frontend/`** (`cd frontend && npm run dev`, open `http://localhost:1420`, inspect all 8 pages, modals, and simulated scan states).
3. **Install Phase 7C Windows Prerequisites** (Visual Studio 2022 C++ Build Tools + Windows 10/11 SDK + Rustup `x86_64-pc-windows-msvc`).
4. **Implement Phase 7C (Tauri 2 + Rust Foundation)** with `CARGO_BUILD_JOBS=2`, least-privilege capabilities (`dialog:allow-open` only), strict CSP, and native folder selection command.
5. **Implement Phase 7D (Python NDJSON Sidecar + PyInstaller)** with dedicated `ssg_engine/sidecar.py` (stderr logging, async cancel handling, stdin EOF shutdown), Rust `sidecar.rs` lifecycle manager, and sidecar integration tests (including benchmarking `--onefile` vs. `--onedir`).
6. **Implement Phase 7E (Live Desktop Dashboard)** by adding `TauriStorageGuardianClient` implementing `StorageGuardianClient`, persisting threshold settings, and verifying an end-to-end packaged desktop scan on a temporary directory.
7. **Optional Hardening Backlog `[ASSUMPTION / OPEN]`:**
   - Add real OS `_winapi.CreateJunction` & NTFS hard-link integration tests run outside sandbox privileges.
   - Evaluate streaming `FileScanner` (`yield FileEntry`) if targeting multi-million-file drives.
   - Update `README.md` with setup/usage instructions and consider ESLint 10 migration once plugin compatibility is verified.

---

## 16. Current Testing and Deployment Status `[VERIFIED]`

### Latest Verified Checks
| Suite / Command | Result | Notes |
| :--- | :--- | :--- |
| `engine\.venv\Scripts\pytest.exe engine\tests -q` | **`91 passed, 3 skipped, 0 failed`** (`20.39s`) | Skipped (env permissions/FS): `test_real_symlink_refused_when_supported`, `test_hard_links_collapsed_accurately_for_physical_identity`, `test_scan_does_not_follow_real_symlinks_when_supported` |
| `engine\.venv\Scripts\ruff.exe check engine` | **`All checks passed!`** | Last run prior to Phase 7B; `engine/` untouched since |
| `engine\.venv\Scripts\ruff.exe format --check engine` | **`39 files already formatted`** | Last run prior to Phase 7B; `engine/` untouched since |
| `frontend`: `npm ci` | **Exit code `0`** (`added 193 packages in 36s`) | Reproducible lockfile install verified; `vite@7.3.8` deduped |
| `frontend`: `npm run typecheck` (`tsc --noEmit`) | **Passed** (`0` errors) | Strict TypeScript enabled |
| `frontend`: `npm run lint` (`eslint .`) | **Passed** (`0` errors, `0` warnings) | Flat ESLint config |
| `frontend`: `npm run build` (`tsc -b && vite build`) | **Passed** (`5.69s`, `1652` modules) | `dist/index.html` `0.52 kB`, CSS `30.46 kB`, JS `336.67 kB` |
| `frontend`: Vite HTTP probe (`127.0.0.1:1429`) | **Partial** (`HTTP 200` on `/` & `/src/main.tsx`) | Wrapper script hung on Windows pipe teardown and was cancelled; **no GUI/Chrome visual render performed** |

### Git & Deployment Status
- **Git `main` / `origin/main`:** Both at `4834196` (`feat: implement storage recommendations engine`).
- **Working Tree (before creating `PROJECT_HANDOVER.md`):**
  - `M .gitignore` (`+8` lines)
  - `?? frontend/` (`35` untracked files; `node_modules/` and `dist/` ignored)
  - `engine/`: **0 changes** (Phases 1–6 untouched)
- **Deployment / Packaging:** **No desktop installer, Tauri bundle, CI/CD workflow, or PyInstaller executable exists yet.** Only the Python `ssg-engine` wheel/editable install and static `frontend/dist/` build exist.

---

*Handover note for Codex:* Read `engine/ssg_engine/db/migrations.py`, `engine/ssg_engine/services/scan_service.py`, `engine/ssg_engine/duplicates/hasher.py`, `engine/ssg_engine/recommendations/engine.py`, and `frontend/src/api/desktopClient.ts` before making changes, preserve all read-only/no-deletion guarantees, and do not modify Phases 1–6 Python code or run `git add .` without explicit user approval.
