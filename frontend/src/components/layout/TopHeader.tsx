import { FolderSearch, FlaskConical } from "lucide-react";
import { NAV_ITEMS } from "@/components/layout/navigation";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { formatDateTime } from "@/utils/format";
import type { PageId, ScanSessionSummary } from "@/types/storage";

interface TopHeaderProps {
  activePage: PageId;
  activeSession: ScanSessionSummary;
  isDemoMode: boolean;
  onNavigateToScan: () => void;
}

export function TopHeader({
  activePage,
  activeSession,
  isDemoMode,
  onNavigateToScan,
}: TopHeaderProps) {
  const pageTitle = NAV_ITEMS.find((item) => item.id === activePage)?.label ?? "Dashboard";

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-[#212733] bg-[#10141c] px-5">
      <div className="flex min-w-0 items-center gap-3">
        <h1 className="text-sm font-semibold tracking-tight text-slate-100">{pageTitle}</h1>
        <span className="hidden h-4 w-px bg-[#27303f] sm:inline-block" />
        <span
          className="hidden truncate font-mono text-xs text-slate-400 md:inline-block"
          title={activeSession.root_path}
        >
          Snapshot #{activeSession.session_id}: {activeSession.root_path}
        </span>
      </div>

      <div className="flex shrink-0 items-center gap-2.5">
        {isDemoMode ? (
          <Badge tone="warning" title="Phase 7B uses mock sample data with no real disk scan">
            <FlaskConical className="h-3 w-3" />
            Sample Data
          </Badge>
        ) : null}
        <span className="hidden text-[11px] text-slate-400 lg:inline">
          Updated {formatDateTime(activeSession.completed_at ?? activeSession.started_at)}
        </span>
        {activePage !== "scan" ? (
          <Button variant="primary" size="sm" onClick={onNavigateToScan}>
            <FolderSearch className="h-3.5 w-3.5" />
            New Scan
          </Button>
        ) : null}
      </div>
    </header>
  );
}
