export type PageId =
  | "dashboard"
  | "scan"
  | "analytics"
  | "large-files"
  | "duplicates"
  | "recommendations"
  | "history"
  | "settings";

export type ScanSessionStatus = "running" | "completed" | "cancelled" | "failed";
export type LiveScanState = "idle" | ScanSessionStatus;

export type RecommendationCategory =
  | "large_files"
  | "old_files"
  | "duplicate_files"
  | "storage_heavy_categories"
  | "storage_heavy_folders";

export type RecommendationPriority = "low" | "medium" | "high";
export type ConfidenceLevel = "low" | "medium" | "high";

export interface ScanSessionSummary {
  session_id: number;
  root_path: string;
  status: ScanSessionStatus;
  started_at: string;
  completed_at: string | null;
  total_files: number;
  total_folders: number;
  total_size_bytes: number;
  skipped_symlinks: number;
  error_count: number;
  duration_seconds: number;
  error_message: string | null;
}

export interface CategoryStat {
  category: string;
  file_count: number;
  total_size_bytes: number;
  share_of_bytes: number;
}

export interface FolderStat {
  folder_path: string;
  parent_path: string | null;
  depth: number;
  direct_file_count: number;
  direct_size_bytes: number;
  recursive_file_count: number;
  recursive_size_bytes: number;
}

export interface LargestFileEntry {
  file_id: number;
  name: string;
  path: string;
  extension: string;
  size_bytes: number;
  modified_at: string | null;
}

export interface AgeBucket {
  label: string;
  min_age_days: number;
  max_age_days: number | null;
  file_count: number;
  total_size_bytes: number;
}

export interface AgeAnalysisReport {
  scan_session_id: number;
  reference_time: string;
  buckets: AgeBucket[];
  missing_timestamp_count: number;
  missing_timestamp_size_bytes: number;
}

export interface DuplicateFileEntry {
  file_id: number;
  name: string;
  path: string;
  modified_at: string | null;
  device_id: number | null;
  inode: number | null;
  nlink: number;
  physical_identity_known: boolean;
}

export interface DuplicateGroup {
  sha256: string;
  file_size_bytes: number;
  total_path_count: number;
  distinct_physical_copies: number;
  has_hard_links: boolean;
  has_unknown_physical_identity: boolean;
  estimated_duplicate_bytes: number;
  entries: DuplicateFileEntry[];
}

export interface DuplicateDetectionReport {
  scan_session_id: number;
  root_path: string;
  cancelled: boolean;
  min_file_size_bytes: number;
  total_files_in_session: number;
  skipped_empty_files: number;
  size_candidate_files: number;
  partial_hashed_files: number;
  full_hashed_files: number;
  duplicate_group_count: number;
  hard_link_only_group_count: number;
  total_duplicate_files: number;
  total_distinct_duplicate_copies: number;
  unknown_physical_identity_files: number;
  estimated_duplicate_bytes: number;
  duration_seconds: number;
  disclaimer: string;
  duplicate_groups: DuplicateGroup[];
  hard_link_only_groups: DuplicateGroup[];
}

export interface RecommendationEvidence {
  rule_name: string;
  threshold_description: string;
  observed_bytes: number;
  total_scanned_bytes: number;
  share_of_scanned_bytes: number | null;
  item_count: number | null;
  criteria_matched: string[];
}

export interface Recommendation {
  recommendation_id: string;
  category: RecommendationCategory;
  priority: RecommendationPriority;
  title: string;
  explanation: string;
  evidence: RecommendationEvidence;
  affected_paths: string[];
  affected_groups: DuplicateGroup[];
  total_observed_bytes: number;
  estimated_recoverable_bytes: number | null;
  confidence: ConfidenceLevel;
  uncertainty_note: string | null;
  generated_at: string;
}

export interface RecommendationReport {
  scan_session_id: number;
  root_path: string;
  generated_at: string;
  cancelled: boolean;
  duplicate_detection_complete: boolean;
  total_scanned_files: number;
  total_scanned_bytes: number;
  recommendation_count: number;
  confirmed_duplicate_recoverable_bytes: number;
  has_uncertain_duplicate_estimates: boolean;
  missing_modified_timestamp_files: number;
  missing_modified_timestamp_bytes: number;
  methodology_note: string;
  recommendations: Recommendation[];
}

export interface ScanProgressUpdate {
  state: LiveScanState;
  rootPath: string;
  percent: number;
  filesScanned: number;
  foldersScanned: number;
  bytesScanned: number;
  currentPath: string | null;
  message: string;
  logs: string[];
}

export interface SampleFolderOption {
  id: string;
  label: string;
  path: string;
  description: string;
  sessionId: number;
}

export interface RecommendationThresholdSettings {
  largeFileMinMiB: number;
  oldFileMinAgeDays: number;
  duplicateMinSizeBytes: number;
  heavyCategoryMinSharePercent: number;
  heavyFolderMinSharePercent: number;
  includeDuplicatesInRecommendations: boolean;
}

export interface SessionSnapshotData {
  session: ScanSessionSummary;
  categories: CategoryStat[];
  folders: FolderStat[];
  largestFiles: LargestFileEntry[];
  ageAnalysis: AgeAnalysisReport;
  duplicates: DuplicateDetectionReport;
  recommendations: RecommendationReport;
}
