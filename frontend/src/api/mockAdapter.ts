import type { RunScanOptions, SessionSnapshot, StorageGuardianClient } from "@/api/desktopClient";
import {
  DEFAULT_THRESHOLD_SETTINGS,
  SAMPLE_FOLDER_OPTIONS,
  SAMPLE_SESSIONS,
  SAMPLE_SNAPSHOTS,
} from "@/data/sampleData";
import type {
  RecommendationThresholdSettings,
  SampleFolderOption,
  ScanProgressUpdate,
  ScanSessionSummary,
} from "@/types/storage";

/**
 * Deterministic in-memory mock adapter for Phase 7B UI development.
 * Never touches the real filesystem, browser File System Access API, or HTTP servers.
 */
export class MockStorageGuardianClient implements StorageGuardianClient {
  readonly isDemoMode = true;
  readonly runtimeLabel = "Mock Adapter (Sample Data — Phase 7B)";

  private sessions: ScanSessionSummary[] = [...SAMPLE_SESSIONS];
  private settings: RecommendationThresholdSettings = { ...DEFAULT_THRESHOLD_SETTINGS };
  private cancelRequested = false;
  private running = false;
  private activeTimer: number | null = null;
  private activeFinish: ((outcome: "cancelled" | "done") => void) | null = null;

  async getSampleDirectoryChoices(): Promise<SampleFolderOption[]> {
    return [...SAMPLE_FOLDER_OPTIONS];
  }

  async listSessions(): Promise<ScanSessionSummary[]> {
    return [...this.sessions];
  }

  async getSessionSnapshot(sessionId: number): Promise<SessionSnapshot | null> {
    const session = this.sessions.find((item) => item.session_id === sessionId);
    if (session?.status !== "completed") return null;

    // Simulations record a summary only. Only the original fixtures have analysis.
    return { session, details: SAMPLE_SNAPSHOTS[sessionId] ?? null };
  }

  async runScan(options: RunScanOptions): Promise<ScanSessionSummary> {
    if (this.running) throw new Error("A simulated scan is already running.");
    this.running = true;
    this.cancelRequested = false;
    try {
      return await this.simulateScan(options);
    } finally {
      this.running = false;
    }
  }

  private async simulateScan(options: RunScanOptions): Promise<ScanSessionSummary> {
    const trimmedRoot = options.rootPath.trim();
    if (!trimmedRoot) {
      throw new Error("A directory path must be selected before starting a scan.");
    }

    const sampleSteps = [
      { pct: 18, files: 3420, folders: 290, bytes: 32_500_000_000, sub: "VM-Images" },
      { pct: 42, files: 7980, folders: 640, bytes: 78_200_000_000, sub: "VideoExports" },
      { pct: 68, files: 12910, folders: 1020, bytes: 129_400_000_000, sub: "Photos2024" },
      { pct: 89, files: 16400, folders: 1320, bytes: 168_900_000_000, sub: "Installers" },
      { pct: 100, files: 18420, folders: 1485, bytes: 184_549_376_000, sub: "Finalizing simulation" },
    ];

    const logs: string[] = [
      `[INFO] Initializing simulated read-only scan session for: ${trimmedRoot}`,
      "[INFO] Reparse points / junctions policy: skip without following",
    ];

    let progress: ScanProgressUpdate = {
      state: "running",
      rootPath: trimmedRoot,
      percent: 5,
      filesScanned: 0,
      foldersScanned: 1,
      bytesScanned: 0,
      currentPath: trimmedRoot,
      message: "Preparing simulated directory queue...",
      logs,
    };

    // Keep the last emitted counters local to this operation, independent of the timer index.
    const emit = (update: ScanProgressUpdate) => {
      progress = update;
      options.onProgress({ ...progress, logs: [...logs] });
    };

    const finish = (status: "completed" | "cancelled" | "failed") => {
      const id = this.nextSessionId();
      const outcome = {
        completed: {
          message: `Completed simulated snapshot (#${id}).`,
          log: `[INFO] Completed simulated scan session #${id}.`,
          startOffsetMs: 2500, duration: 2.3, skipped: 14, errors: 2,
        },
        cancelled: {
          message: "Simulated scan cancelled cleanly.",
          log: "[WARN] Cancellation requested by user. Simulation stopped.",
          startOffsetMs: 2000, duration: 1.8, skipped: 0, errors: 0,
        },
        failed: {
          message: "Simulated PermissionError: Target subfolder is inaccessible.",
          log: "[ERROR] Simulated PermissionError: Target subfolder is inaccessible.",
          startOffsetMs: 1000, duration: 0.9, skipped: 0, errors: 1,
        },
      }[status];
      const session: ScanSessionSummary = {
        session_id: id,
        root_path: trimmedRoot,
        status,
        started_at: new Date(Date.now() - outcome.startOffsetMs).toISOString(),
        completed_at: new Date().toISOString(),
        total_files: progress.filesScanned,
        total_folders: progress.foldersScanned,
        total_size_bytes: progress.bytesScanned,
        skipped_symlinks: outcome.skipped,
        error_count: outcome.errors,
        duration_seconds: outcome.duration,
        error_message: status === "failed" ? outcome.message : null,
      };
      this.sessions = [session, ...this.sessions];
      logs.push(outcome.log);
      emit({ ...progress, state: status, currentPath: null, message: outcome.message });
      return session;
    };

    emit(progress);
    for (const [i, step] of sampleSteps.entries()) {
      const outcome = await this.waitStep(420);
      if (outcome === "cancelled" || this.cancelRequested) {
        return finish("cancelled");
      }

      if (options.simulateFailure && i === 1) {
        return finish("failed");
      }

      const currentTarget = `${trimmedRoot}\\${step.sub}`;
      logs.push(`[INFO] Sample batch ${i + 1}/${sampleSteps.length}: ${step.files} files (${step.pct}%)`);
      const update = {
        ...progress,
        percent: step.pct,
        filesScanned: step.files,
        foldersScanned: step.folders,
        bytesScanned: step.bytes,
        currentPath: currentTarget,
        message: `Scanning simulated path ${currentTarget}...`,
      };
      if (step.pct === 100) {
        // Publish the final counters and completed status in a single event.
        progress = update;
        break;
      }
      emit(update);
    }

    return finish("completed");
  }

  async cancelActiveScan(): Promise<void> {
    if (!this.running || this.cancelRequested) return;
    this.cancelRequested = true;
    if (this.activeTimer !== null) {
      window.clearTimeout(this.activeTimer);
      this.activeTimer = null;
    }
    if (this.activeFinish) {
      const finish = this.activeFinish;
      this.activeFinish = null;
      finish("cancelled");
    }
  }

  async getSettings(): Promise<RecommendationThresholdSettings> {
    return { ...this.settings };
  }

  async updateSettings(
    next: RecommendationThresholdSettings,
  ): Promise<RecommendationThresholdSettings> {
    this.settings = { ...next };
    return { ...this.settings };
  }

  private waitStep(ms: number): Promise<"cancelled" | "done"> {
    if (this.cancelRequested) return Promise.resolve("cancelled");
    return new Promise((resolve) => {
      this.activeFinish = resolve;
      this.activeTimer = window.setTimeout(() => {
        if (this.activeFinish !== resolve) return;
        this.activeTimer = null;
        this.activeFinish = null;
        resolve(this.cancelRequested ? "cancelled" : "done");
      }, ms);
    });
  }

  private nextSessionId(): number {
    return Math.max(100, ...this.sessions.map((s) => s.session_id)) + 1;
  }
}

export const desktopClient: StorageGuardianClient = new MockStorageGuardianClient();
