import type {
  RecommendationThresholdSettings,
  SampleFolderOption,
  ScanProgressUpdate,
  ScanSessionSummary,
  SessionSnapshotData,
} from "@/types/storage";

export interface SessionSnapshot {
  session: ScanSessionSummary;
  details: SessionSnapshotData | null;
}

export interface RunScanOptions {
  rootPath: string;
  simulateFailure?: boolean;
  onProgress: (update: ScanProgressUpdate) => void;
}

/**
 * Typed abstraction separating React UI from native Tauri IPC.
 *
 * Phase 7B binds this interface to MockStorageGuardianClient.
 * Phase 7D/7E will swap in a Tauri invoke() + event listener client backed by
 * the Rust-managed Python NDJSON sidecar without changing page components.
 */
export interface StorageGuardianClient {
  readonly isDemoMode: boolean;
  readonly runtimeLabel: string;

  getSampleDirectoryChoices(): Promise<SampleFolderOption[]>;
  listSessions(): Promise<ScanSessionSummary[]>;
  getSessionSnapshot(sessionId: number): Promise<SessionSnapshot | null>;

  runScan(options: RunScanOptions): Promise<ScanSessionSummary>;
  cancelActiveScan(): Promise<void>;

  getSettings(): Promise<RecommendationThresholdSettings>;
  updateSettings(next: RecommendationThresholdSettings): Promise<RecommendationThresholdSettings>;
}
