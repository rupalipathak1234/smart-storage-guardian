import { useEffect, useRef, useState } from "react";
import type { StorageGuardianClient } from "@/api/desktopClient";
import type { SampleFolderOption, ScanProgressUpdate, ScanSessionSummary } from "@/types/storage";

const idle: ScanProgressUpdate = {
  state: "idle",
  rootPath: "",
  percent: 0,
  filesScanned: 0,
  foldersScanned: 0,
  bytesScanned: 0,
  currentPath: null,
  message: "Select a sample directory and click Start Scan to test the Phase 7B mock flow.",
  logs: [],
};

interface Operation {
  id: symbol;
  cancelling: boolean;
  terminal: boolean;
}

export function useScan(
  client: StorageGuardianClient,
  onScanRecorded: (session: ScanSessionSummary) => void,
) {
  const [sampleFolders, setSampleFolders] = useState<SampleFolderOption[]>([]);
  const [selectedDirectory, chooseDirectory] = useState("");
  const [simulateFailure, setSimulateFailure] = useState(false);
  const [progress, setProgress] = useState(idle);
  // The ref locks synchronously, even before React renders the disabled controls.
  const active = useRef<Operation | null>(null);
  const [operationId, setOperationId] = useState<symbol | null>(null);

  useEffect(() => {
    let disposed = false;
    void client.getSampleDirectoryChoices().then((choices) => {
      if (disposed) return;
      setSampleFolders(choices);
      chooseDirectory((previous) => previous || choices[0]?.path || "");
    }).catch(() => {
      if (!disposed) setProgress({ ...idle, message: "Sample directories unavailable." });
    });
    return () => {
      disposed = true;
      const current = active.current;
      active.current = null;
      if (current && !current.terminal && !current.cancelling) {
        void client.cancelActiveScan().catch(() => console.warn("Scan shutdown failed."));
      }
    };
  }, [client]);

  const handleStartScan = async () => {
    if (active.current || !selectedDirectory.trim()) return;
    const current: Operation = { id: Symbol(), cancelling: false, terminal: false };
    active.current = current;
    setOperationId(current.id);
    try {
      const session = await client.runScan({
        rootPath: selectedDirectory,
        simulateFailure,
        onProgress(update) {
          if (active.current !== current || current.terminal) return;
          if (current.cancelling && update.state === "running") return;
          current.terminal = update.state !== "running";
          setProgress(update);
        },
      });
      // Only the settled operation records history, never a progress notification.
      if (active.current === current) onScanRecorded(session);
    } catch {
      if (active.current === current && !current.terminal) {
        setProgress({ ...idle, state: "failed", rootPath: selectedDirectory, message: "Scan failed." });
      }
    } finally {
      if (active.current === current) {
        active.current = null;
        setOperationId(null);
      }
    }
  };

  const handleCancelScan = async () => {
    const operation = active.current;
    if (!operation || operation.id !== operationId || operation.cancelling || operation.terminal) return;
    operation.cancelling = true;
    try {
      await client.cancelActiveScan();
    } catch {
      if (active.current === operation && !operation.terminal) {
        operation.cancelling = false;
        setProgress((prev) => ({ ...prev, message: "Cancellation failed. Try again." }));
      }
    }
  };

  return {
    sampleFolders,
    selectedDirectory,
    setSelectedDirectory(path: string) {
      if (!active.current) chooseDirectory(path);
    },
    simulateFailure,
    setSimulateFailure,
    progress,
    isRunning: operationId !== null,
    handleStartScan,
    handleCancelScan,
  };
}
