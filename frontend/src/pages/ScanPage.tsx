import {
  AlertTriangle,
  CheckCircle2,
  FolderOpen,
  Play,
  ShieldAlert,
  Square,
  XCircle,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { StorageGuardianClient } from "@/api/desktopClient";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import { Dialog } from "@/components/ui/Dialog";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { formatBytes, formatNumber } from "@/utils/format";
import type {
  LiveScanState,
  SampleFolderOption,
  ScanProgressUpdate,
  ScanSessionSummary,
} from "@/types/storage";

interface ScanPageProps {
  client: StorageGuardianClient;
  onScanRecorded: (session: ScanSessionSummary) => void;
}

const STATE_BADGE_TONE: Record<LiveScanState, BadgeTone> = {
  idle: "neutral",
  running: "info",
  completed: "success",
  cancelled: "warning",
  failed: "danger",
};

export function ScanPage({ client, onScanRecorded }: ScanPageProps) {
  const [sampleFolders, setSampleFolders] = useState<SampleFolderOption[]>([]);
  const [selectedDirectory, setSelectedDirectory] = useState<string>("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [simulateFailure, setSimulateFailure] = useState(false);

  const [progress, setProgress] = useState<ScanProgressUpdate>({
    state: "idle",
    rootPath: "",
    percent: 0,
    filesScanned: 0,
    foldersScanned: 0,
    bytesScanned: 0,
    currentPath: null,
    message: "Select a sample directory and click Start Scan to test the Phase 7B mock flow.",
    logs: [],
  });

  useEffect(() => {
    void client.getSampleDirectoryChoices().then((choices) => {
      setSampleFolders(choices);
      if (choices.length > 0) {
        setSelectedDirectory((prev) => prev || choices[0].path);
      }
    });
  }, [client]);

  const isRunning = progress.state === "running";

  const handleStartScan = async () => {
    if (!selectedDirectory.trim() || isRunning) {
      return;
    }
    const result = await client.runScan({
      rootPath: selectedDirectory,
      simulateFailure,
      onProgress: (update) => setProgress(update),
    });
    onScanRecorded(result);
  };

  const handleCancelScan = async () => {
    if (!isRunning) {
      return;
    }
    await client.cancelActiveScan();
  };

  const progressTone =
    progress.state === "completed"
      ? "success"
      : progress.state === "cancelled"
        ? "warning"
        : progress.state === "failed"
          ? "danger"
          : "info";

  return (
    <div className="space-y-4">
      <DemoBanner
        title="Simulated Scan Workflow (Mock Adapter Only)"
        detail="No real local filesystem directories are accessed or scanned in Phase 7B. Native folder picking (tauri-plugin-dialog) and Python sidecar scanning arrive in Phases 7C–7D."
      />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Target Directory Selection</CardTitle>
            <p className="text-[11px] text-slate-400">
              Folder picker placeholder — browser File System Access APIs are intentionally unused
            </p>
          </div>
          <Badge tone={STATE_BADGE_TONE[progress.state]} className="uppercase">
            Status: {progress.state}
          </Badge>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="flex-1 rounded-md border border-[#27303f] bg-[#0e1218] px-3 py-2 font-mono text-xs text-slate-200">
              {selectedDirectory || "No directory selected"}
            </div>
            <Button
              variant="secondary"
              disabled={isRunning}
              onClick={() => setPickerOpen(true)}
            >
              <FolderOpen className="h-4 w-4 text-sky-400" />
              Choose Sample Folder
            </Button>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-[#202632] bg-[#10141b] px-3.5 py-2.5">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={simulateFailure}
                disabled={isRunning}
                onChange={(e) => setSimulateFailure(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 accent-sky-500"
              />
              <span>Simulate permission failure (`failed` state test)</span>
            </label>

            <div className="flex items-center gap-2">
              <Button
                variant="danger-outline"
                disabled={!isRunning}
                onClick={() => void handleCancelScan()}
              >
                <Square className="h-3.5 w-3.5" />
                Cancel Scan
              </Button>
              <Button
                variant="primary"
                disabled={isRunning || !selectedDirectory.trim()}
                onClick={() => void handleStartScan()}
              >
                <Play className="h-3.5 w-3.5" />
                Start Simulated Scan
              </Button>
            </div>
          </div>

          <div className="space-y-2 rounded-md border border-[#212733] bg-[#0e1218] p-4">
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-2 font-medium text-slate-200">
                {progress.state === "completed" ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                ) : progress.state === "failed" ? (
                  <XCircle className="h-4 w-4 text-rose-400" />
                ) : progress.state === "cancelled" ? (
                  <AlertTriangle className="h-4 w-4 text-amber-400" />
                ) : (
                  <ShieldAlert className="h-4 w-4 text-sky-400" />
                )}
                <span>{progress.message}</span>
              </span>
              <span className="font-mono text-slate-300">{progress.percent}%</span>
            </div>

            <ProgressBar value={progress.percent} tone={progressTone} label="Scan progress" />

            <div className="grid grid-cols-1 gap-3 pt-2 text-xs sm:grid-cols-3">
              <div className="rounded border border-[#1f2530] bg-[#131822] px-3 py-2">
                <div className="text-[11px] text-slate-400">Discovered Files (Mock)</div>
                <div className="mt-0.5 font-mono font-semibold text-slate-100">
                  {formatNumber(progress.filesScanned)}
                </div>
              </div>
              <div className="rounded border border-[#1f2530] bg-[#131822] px-3 py-2">
                <div className="text-[11px] text-slate-400">Folders Traversed (Mock)</div>
                <div className="mt-0.5 font-mono font-semibold text-slate-100">
                  {formatNumber(progress.foldersScanned)}
                </div>
              </div>
              <div className="rounded border border-[#1f2530] bg-[#131822] px-3 py-2">
                <div className="text-[11px] text-slate-400">Size Observed (Mock)</div>
                <div className="mt-0.5 font-mono font-semibold text-slate-100">
                  {formatBytes(progress.bytesScanned)}
                </div>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Execution Event Log (Mock Output Stream)</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="max-h-48 overflow-y-auto rounded border border-[#202632] bg-[#0a0d12] p-3 font-mono text-[11px] leading-relaxed text-slate-300">
            {progress.logs.length === 0 ? (
              <span className="text-slate-500">No scan events recorded yet.</span>
            ) : (
              progress.logs.map((line, index) => <div key={index}>{line}</div>)
            )}
          </div>
        </CardContent>
      </Card>

      <Dialog
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        title="Select Sample Directory (Placeholder Dialog)"
        subtitle="Phase 7C replaces this dialog with Rust/Tauri native folder selection."
        footer={
          <Button variant="secondary" onClick={() => setPickerOpen(false)}>
            Close
          </Button>
        }
      >
        <div className="space-y-2.5">
          {sampleFolders.map((option) => {
            const active = option.path === selectedDirectory;
            return (
              <button
                key={option.id}
                type="button"
                onClick={() => {
                  setSelectedDirectory(option.path);
                  setPickerOpen(false);
                }}
                className={`w-full rounded-md border p-3 text-left transition-colors cursor-pointer ${
                  active
                    ? "border-sky-500/50 bg-sky-950/30"
                    : "border-[#252c38] bg-[#10141b] hover:bg-[#19202b]"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-100">{option.label}</span>
                  {active ? <Badge tone="info">Selected</Badge> : null}
                </div>
                <div className="mt-1 font-mono text-[11px] text-sky-300">{option.path}</div>
                <div className="mt-1 text-[11px] text-slate-400">{option.description}</div>
              </button>
            );
          })}
        </div>
      </Dialog>
    </div>
  );
}
