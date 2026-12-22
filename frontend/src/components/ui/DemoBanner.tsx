import { FlaskConical, ShieldCheck } from "lucide-react";

interface DemoBannerProps {
  title?: string;
  detail?: string;
}

export function DemoBanner({
  title = "Demo / Sample Data Mode (Phase 7B Frontend Foundation)",
  detail = "Displaying sample scan snapshots through MockStorageGuardianClient. Live Windows scanning and Tauri/Python sidecar IPC connect in Phases 7C–7E. Read-only mode: no files are modified or deleted.",
}: DemoBannerProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-amber-500/30 bg-amber-950/20 px-3.5 py-2.5 text-xs text-amber-200/90">
      <div className="flex items-start gap-2.5">
        <FlaskConical className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
        <div>
          <span className="font-semibold text-amber-200">{title}: </span>
          <span className="text-amber-100/80">{detail}</span>
        </div>
      </div>
      <div className="inline-flex items-center gap-1.5 rounded border border-emerald-500/30 bg-emerald-950/30 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
        <ShieldCheck className="h-3.5 w-3.5" />
        Read-Only Diagnostic UI
      </div>
    </div>
  );
}
