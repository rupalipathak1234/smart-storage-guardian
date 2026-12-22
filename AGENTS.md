# Smart Storage Guardian development rules

These rules apply throughout this repository.

## 1. Project identity and objectives

Smart Storage Guardian is a privacy-first, offline Windows desktop storage analysis application. Help users understand storage usage, compare local snapshots, identify exact duplicates and review explainable recommendations.

Continue the existing implementation. Never rebuild from scratch without explicit approval. Preserve the Python engine, SQLite storage and React, TypeScript and Tailwind CSS frontend. Keep the planned Tauri 2 host in Rust. It will manage a Python sidecar using newline-delimited JSON (NDJSON) over standard input and output. Reserve standard error for logs.

Read `PROJECT_HANDOVER.md` for context and verify the current state against source and Git before working.

## 2. Non-negotiable safety requirements

- Keep scanned user files strictly read-only. Never introduce file deletion, moving, renaming, cleanup execution or metadata changes. Application-owned SQLite persistence is permitted.
- Keep all analysis offline. No cloud APIs, telemetry, background scanning or localhost HTTP backend.
- Never give React or the WebView direct filesystem or shell access. Route native operations through narrowly scoped Rust commands.
- Preserve Windows symlink, junction, reparse-point and hard-link protections. Keep hard links distinct from independent physical copies.
- Never describe files as safe to delete. Keep recommendations review-only. Separate priority, confidence and potential recovery. Leave unsupported estimates unknown and avoid adding overlapping totals.
- Never fabricate scan results, progress, duplicate identities or recoverable storage estimates. Label simulations clearly and keep them separate from live data.

## 3. Development rules

- Preserve working functionality and existing coding conventions. Avoid unnecessary dependencies and architectural changes.
- Obtain separate explicit approval before modifying any existing Phase 1–6 Python module.
- Preserve the dark theme and eight-page navigation covering Dashboard, Scan, Storage Analytics, Large Files, Duplicates, Recommendations, Scan History and Settings.
- Work incrementally on one approved task or phase at a time. Present a plan before significant changes. Ask for clarification when requirements are uncertain. Never silently expand scope.

## 4. Git and repository safety

- Protect all uncommitted Phase 7B frontend work. Check the working tree and preserve existing changes.
- Never run `git add .`. Stage only explicitly reviewed and authorized file paths.
- Obtain explicit approval before committing, pushing, pulling, merging, resetting, stashing, switching branches or performing any destructive Git operation.
- Never commit secrets, local databases, virtual environments, `node_modules`, generated builds or binaries. Preserve `frontend/package-lock.json`.
- The broad `lib/` rule in `.gitignore` can hide source directories at any depth. Check that intended files are visible to Git.
- Never access, modify, delete, or use the sibling smart-storage-guardian-backup directory as a development workspace. Treat it as a protected emergency backup.

## 5. Hardware-aware development

- Target the existing Windows laptop with approximately 8 GB RAM and a dual-core processor. Run resource-intensive checks sequentially.
- Start Rust builds with at most two jobs. Reduce to one if memory is tight.
- Allow only one active heavy operation and one managed Python sidecar process at a time. Avoid unnecessary background processes.
- Use small, controlled test directories during initial integration. Never scan entire drives during development testing.

## 6. Testing and verification

- After implementation, run the relevant authorized tests. Respect restrictions on builds, tests and generated files.
- For frontend validation, explicitly check both referenced TypeScript projects. From `frontend/`, use the installed TypeScript compiler with `tsc --noEmit -p tsconfig.app.json` and `tsc --noEmit -p tsconfig.node.json`. The root check alone is insufficient.
- Visually verify UI behavior when applicable and authorized. Check that the displayed session matches the selection. Never silently substitute sample data for real results.
- Claim a pass only after successful execution. Separate historical results from newly verified results. Report failures, skips, checks omitted and remaining limitations.

## 7. Current development roadmap

Each step requires authorization. This sequence does not grant permission to proceed.

1. Preserve and validate the original Phase 7B frontend.
2. Create an explicitly approved Git checkpoint.
3. Correct approved Phase 7B frontend issues.
4. Install approved Windows native build prerequisites.
5. Establish the Tauri 2 and Rust foundation in Phase 7C.
6. Integrate the Python NDJSON sidecar in Phase 7D.
7. Connect the live desktop dashboard in Phase 7E.
8. Complete end-to-end testing, security hardening and Windows packaging.

## 8. Known findings to track

The takeover audit used static inspection. The middle column records evidence at audit time. The last column lists outstanding checks for future authorized work. No runtime reproduction is implied.

| ID | Confirmed in Git, source or configuration | Remaining verification |
| --- | --- | --- |
| H1 | All 35 Phase 7B frontend files were untracked. | Recheck the inventory before the checkpoint. |
| H2 | The mock adapter returns snapshot 104 for unknown session IDs. | Complete a simulated scan and compare the dashboard with the selected history entry. |
| H3 | Scan state belongs to the Scan page while the shared adapter owns timers and cancellation. | Navigate away and back mid-scan. Check for lost progress, overlapping operations and cancellation errors. |
| H4 | Root validation resolves the chosen path without explicitly rejecting linked or remote roots. | Verify local-only selection and root handling with controlled Windows fixtures. |
| M1 | The root TypeScript configuration has an empty file list and two references. The script runs plain `tsc --noEmit`. | Check both projects explicitly and confirm which files the script checks. |
| M2 | The scanner and scan service lack real scan progress callbacks. | Verify that live progress reflects actual stages and available measurements. |
| M3 | The frontend session summary needs timestamps and an error message absent from `ScanReport.to_dict()`. | Validate mapping from the session record through the sidecar to the UI. |
| M4 | The scanner retains every file entry in memory before batch persistence. | Measure peak memory with progressively larger controlled fixtures. |
| M5 | Windows directory checks and opening by path are separate operations. A directory could change between them. | Assess traversal behavior in isolated Windows tests. The race was not reproduced. |
| M6 | A running session is recorded before scanning and finalized later. | Check whether abrupt interruption leaves a stale running session and verify recovery. |
| M7 | The mock adapter stores settings only in memory. | Check reload behavior and later verify persistence in the desktop app. |

## 9. Communication and completion

After every authorized task, explain in beginner-friendly language what was done, which files were created or modified, which commands ran, which tests ran and their actual results, remaining risks or blockers, and the recommended next step.

Stop and wait for explicit user approval before starting another development phase.
