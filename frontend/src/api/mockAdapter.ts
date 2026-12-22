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
      { pct: 100, files: 18420, folders: 1485, bytes: 184_549_376_000, sub: "Finalizing SQLite" },
    ];

    const logs: string[] = [
      `[INFO] Initializing simulated read-only scan session for: ${trimmedRoot}`,
      "[INFO] Reparse points / junctions policy: skip without following",
    ];

    const emit = (update: ScanProgressUpdate) => {
      options.onProgress({ ...update, logs: [...logs] });
    };

    emit({
      state: "running",
      rootPath: trimmedRoot,
      percent: 5,
      filesScanned: 0,
      foldersScanned: 1,
      bytesScanned: 0,
      currentPath: trimmedRoot,
      message: "Preparing simulated directory queue...",
      logs,
    });

    for (let i = 0; i < sampleSteps.length; i += 1) {
      const outcome = await this.waitStep(420);
      if (outcome === "cancelled" || this.cancelRequested) {
        logs.push("[WARN] Cancellation requested by user. Rolling back uncommitted batch.");
        const cancelledSession: ScanSessionSummary = {
          session_id: this.nextSessionId(),
          root_path: trimmedRoot,
          status: "cancelled",
          started_at: new Date(Date.now() - 2000).toISOString(),
          completed_at: new Date().toISOString(),
          total_files: sampleSteps[Math.max(0, i - 1)].files,
          total_folders: sampleSteps[Math.max(0, i - 1)].folders,
          total_size_bytes: sampleSteps[Math.max(0, i - 1)].bytes,
          skipped_symlinks: 4,
          error_count: 0,
          duration_seconds: 1.8,
          error_message: null,
        };
        this.sessions = [cancelledSession, ...this.sessions];
        emit({
          state: "cancelled",
          rootPath: trimmedRoot,
          percent: sampleSteps[Math.max(0, i - 1)].pct,
          filesScanned: cancelledSession.total_files,
          foldersScanned: cancelledSession.total_folders,
          bytesScanned: cancelledSession.total_size_bytes,
          currentPath: null,
          message: "Simulated scan cancelled cleanly.",
          logs,
        });
        return cancelledSession;
      }

      if (options.simulateFailure && i === 1) {
        const errMsg = "Simulated PermissionError: Target subfolder is inaccessible.";
        logs.push(`[ERROR] ${errMsg}`);
        const failedSession: ScanSessionSummary = {
          session_id: this.nextSessionId(),
          root_path: trimmedRoot,
          status: "failed",
          started_at: new Date(Date.now() - 1000).toISOString(),
          completed_at: new Date().toISOString(),
          total_files: 0,
          total_folders: sampleSteps[0].folders,
          total_size_bytes: 0,
          skipped_symlinks: 0,
          error_count: 1,
          duration_seconds: 0.9,
          error_message: errMsg,
        };
        this.sessions = [failedSession, ...this.sessions];
        emit({
          state: "failed",
          rootPath: trimmedRoot,
          percent: sampleSteps[0].pct,
          filesScanned: sampleSteps[0].files,
          foldersScanned: sampleSteps[0].folders,
          bytesScanned: sampleSteps[0].bytes,
          currentPath: `${trimmedRoot}\\${sampleSteps[1].sub}`,
          message: errMsg,
          logs,
        });
        return failedSession;
      }

      const step = sampleSteps[i];
      const currentTarget = `${trimmedRoot}\\${step.sub}`;
      logs.push(`[INFO] Sample batch ${i + 1}/5: ${step.files} files (${step.pct}%)`);
      emit({
        state: "running",
        rootPath: trimmedRoot,
        percent: step.pct,
        filesScanned: step.files,
        foldersScanned: step.folders,
        bytesScanned: step.bytes,
        currentPath: currentTarget,
        message: `Scanning simulated path ${currentTarget}...`,
        logs,
      });
    }

    const completedSession: ScanSessionSummary = {
      session_id: this.nextSessionId(),
      root_path: trimmedRoot,
      status: "completed",
      started_at: new Date(Date.now() - 2500).toISOString(),
      completed_at: new Date().toISOString(),
      total_files: 18420,
      total_folders: 1485,
      total_size_bytes: 184_549_376_000,
      skipped_symlinks: 14,
      error_count: 2,
      duration_seconds: 2.3,
      error_message: null,
    };
    this.sessions = [completedSession, ...this.sessions];
    logs.push(`[INFO] Completed simulated scan session #${completedSession.session_id}.`);
    emit({
      state: "completed",
      rootPath: trimmedRoot,
      percent: 100,
      filesScanned: completedSession.total_files,
      foldersScanned: completedSession.total_folders,
      bytesScanned: completedSession.total_size_bytes,
      currentPath: null,
      message: `Completed simulated snapshot (#${completedSession.session_id}).`,
      logs,
    });
    return completedSession;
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
