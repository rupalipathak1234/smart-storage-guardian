import { HardDrive, Shield } from "lucide-react";
import { NAV_ITEMS } from "@/components/layout/navigation";
import { cn } from "@/utils/format";
import type { PageId } from "@/types/storage";

interface SidebarProps {
  activePage: PageId;
  onNavigate: (page: PageId) => void;
  recommendationCount: number;
  duplicateGroupCount: number;
}

export function Sidebar({
  activePage,
  onNavigate,
  recommendationCount,
  duplicateGroupCount,
}: SidebarProps) {
  return (
    <aside className="flex w-60 shrink-0 flex-col border-r border-[#212733] bg-[#10141c]">
      <div className="flex items-center gap-2.5 border-b border-[#1f2530] px-4 py-3.5">
        <div className="flex h-8 w-8 items-center justify-center rounded-md border border-sky-500/35 bg-sky-950/50 text-sky-400">
          <HardDrive className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <div className="truncate text-xs font-semibold tracking-tight text-slate-100">
            Smart Storage Guardian
          </div>
          <div className="text-[11px] text-slate-400">Storage Diagnostics</div>
        </div>
      </div>

      <nav aria-label="Primary navigation" className="flex-1 space-y-0.5 overflow-y-auto px-2.5 py-3">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activePage === item.id;
          const badgeCount =
            item.id === "recommendations"
              ? recommendationCount
              : item.id === "duplicates"
                ? duplicateGroupCount
                : null;

          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onNavigate(item.id)}
              aria-current={isActive ? "page" : undefined}
              className={cn(
                "flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-xs font-medium transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70",
                isActive
                  ? "border border-sky-500/30 bg-[#1a2433] text-sky-100"
                  : "border border-transparent text-slate-400 hover:bg-[#161c26] hover:text-slate-100",
              )}
            >
              <span className="flex items-center gap-2.5">
                <Icon
                  className={cn("h-4 w-4 shrink-0", isActive ? "text-sky-400" : "text-slate-500")}
                />
                <span>{item.label}</span>
              </span>
              {badgeCount !== null && badgeCount > 0 ? (
                <span className="rounded bg-[#222a38] px-1.5 py-0.5 text-[10px] font-semibold text-slate-300">
                  {badgeCount}
                </span>
              ) : null}
            </button>
          );
        })}
      </nav>

      <div className="border-t border-[#1f2530] p-3">
        <div className="rounded-md border border-[#222833] bg-[#131822] p-2.5 text-[11px] text-slate-400">
          <div className="flex items-center gap-1.5 font-medium text-emerald-300">
            <Shield className="h-3.5 w-3.5" />
            <span>Offline &amp; Read-Only</span>
          </div>
          <p className="mt-1 leading-relaxed text-slate-400">
            No automatic deletion, no background cloud sync, no browser filesystem access.
          </p>
        </div>
      </div>
    </aside>
  );
}
