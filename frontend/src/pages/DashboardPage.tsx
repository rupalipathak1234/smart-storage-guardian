import {
  ArrowRight,
  CopyCheck,
  FileText,
  FolderTree,
  HardDrive,
  Lightbulb,
} from "lucide-react";
import type { SessionSnapshot } from "@/api/desktopClient";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from "@/components/ui/Table";
import {
  formatBytes,
  formatDateTime,
  formatDuration,
  formatNumber,
  formatPercent,
} from "@/utils/format";
import type { PageId, ScanSessionSummary, SessionSnapshotData } from "@/types/storage";

interface DashboardPageProps {
  snapshot: SessionSnapshot;
  recentSessions: ScanSessionSummary[];
  onNavigate: (page: PageId) => void;
}

function statusBadgeTone(status: ScanSessionSummary["status"]): BadgeTone {
  switch (status) {
    case "completed":
      return "success";
    case "running":
      return "info";
    case "cancelled":
      return "warning";
    case "failed":
      return "danger";
  }
}

export function DashboardPage({ snapshot, recentSessions, onNavigate }: DashboardPageProps) {
  const { session, details } = snapshot;

  return (
    <div className="space-y-4">
      <DemoBanner />

      <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card>
          <CardContent className="flex items-start justify-between">
            <div>
              <p className="text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                Total Scanned Storage
              </p>
              <p className="mt-1.5 text-xl font-semibold text-slate-100">
                {formatBytes(session.total_size_bytes)}
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                Sample snapshot #{session.session_id}
              </p>
            </div>
            <HardDrive className="h-4 w-4 text-sky-400" />
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start justify-between">
            <div>
              <p className="text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                Scanned Files
              </p>
              <p className="mt-1.5 text-xl font-semibold text-slate-100">
                {formatNumber(session.total_files)}
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                {session.skipped_symlinks} symlinks/junctions skipped
              </p>
            </div>
            <FileText className="h-4 w-4 text-slate-400" />
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start justify-between">
            <div>
              <p className="text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                Scanned Folders
              </p>
              <p className="mt-1.5 text-xl font-semibold text-slate-100">
                {formatNumber(session.total_folders)}
              </p>
              <p className="mt-1 text-[11px] text-slate-400">
                {session.error_count} isolated access warnings
              </p>
            </div>
            <FolderTree className="h-4 w-4 text-slate-400" />
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start justify-between">
            <div>
              <p className="text-[11px] font-medium tracking-wide text-slate-400 uppercase">
                Last Scan Status
              </p>
              <div className="mt-1.5 flex items-center gap-2">
                <Badge tone={statusBadgeTone(session.status)} className="uppercase">
                  {session.status}
                </Badge>
                <span className="text-xs text-slate-300">
                  {formatDuration(session.duration_seconds)}
                </span>
              </div>
              <p className="mt-1.5 text-[11px] text-slate-400">
                {details
                  ? `${formatBytes(details.recommendations.confirmed_duplicate_recoverable_bytes)} potential dup savings`
                  : "Duplicate savings unavailable"}
              </p>
            </div>
            <CopyCheck className="h-4 w-4 text-emerald-400" />
          </CardContent>
        </Card>
      </section>

      {details ? (
        <DashboardDetails details={details} recentSessions={recentSessions} onNavigate={onNavigate} />
      ) : (
        <Card>
          <CardContent>
            <CardTitle>Scan summary only</CardTitle>
            <p className="mt-2 break-all font-mono text-xs text-slate-300 md:hidden">
              {session.root_path}
            </p>
            <p className="mt-2 text-sm text-slate-400">
              Detailed results are unavailable for simulated scan #{session.session_id}.
              This simulation recorded totals only.
            </p>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function DashboardDetails({
  details, recentSessions, onNavigate,
}: Omit<DashboardPageProps, "snapshot"> & { details: SessionSnapshotData }) {
  const { categories, largestFiles, duplicates, recommendations } = details;
  return (
    <>
      <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-6">
          <CardHeader>
            <div>
              <CardTitle>Storage Categories (Sample Breakdown)</CardTitle>
              <p className="text-[11px] text-slate-400">
                Grouped from persisted extensions — native chart layout placeholder
              </p>
            </div>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("analytics")}>
              Details
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </CardHeader>
          <CardContent className="space-y-3">
            {categories.slice(0, 6).map((cat) => (
              <div key={cat.category} className="space-y-1">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-slate-200">{cat.category}</span>
                  <span className="font-mono text-[11px] text-slate-400">
                    {formatBytes(cat.total_size_bytes)} &middot; {formatNumber(cat.file_count)} files
                    ({formatPercent(cat.share_of_bytes)})
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded bg-[#1d232e]">
                  <div
                    className="h-full rounded bg-sky-500/80"
                    style={{ width: `${Math.max(2, Math.round(cat.share_of_bytes * 100))}%` }}
                  />
                </div>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card className="xl:col-span-6">
          <CardHeader>
            <div>
              <CardTitle>Recommendations Summary (Review Only)</CardTitle>
              <p className="text-[11px] text-slate-400">
                Priority reflects storage-review importance, never deletion safety
              </p>
            </div>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("recommendations")}>
              View All
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </CardHeader>
          <CardContent className="space-y-2.5">
            {recommendations.recommendations.slice(0, 4).map((rec) => (
              <div
                key={rec.recommendation_id}
                className="flex items-start justify-between gap-3 rounded-md border border-[#202632] bg-[#10141b] px-3 py-2.5"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <Badge
                      tone={
                        rec.priority === "high"
                          ? "warning"
                          : rec.priority === "medium"
                            ? "info"
                            : "neutral"
                      }
                      className="uppercase"
                    >
                      {rec.priority}
                    </Badge>
                    <span className="text-[11px] text-slate-400 uppercase">
                      {rec.category.replace(/_/g, " ")}
                    </span>
                  </div>
                  <p className="mt-1 truncate text-xs font-medium text-slate-100">{rec.title}</p>
                </div>
                <div className="shrink-0 text-right font-mono text-xs">
                  <div className="text-slate-200">{formatBytes(rec.total_observed_bytes)}</div>
                  <div className="text-[11px] text-slate-400">
                    {rec.estimated_recoverable_bytes !== null
                      ? `~${formatBytes(rec.estimated_recoverable_bytes)} dup`
                      : "Observed"}
                  </div>
                </div>
              </div>
            ))}
            <div className="flex items-center justify-between pt-1 text-[11px] text-slate-400">
              <span className="inline-flex items-center gap-1">
                <Lightbulb className="h-3.5 w-3.5 text-amber-400" />
                {recommendations.recommendation_count} sample items &middot;{" "}
                {duplicates.duplicate_group_count} duplicate groups
              </span>
              <button
                type="button"
                onClick={() => onNavigate("duplicates")}
                className="text-sky-400 hover:underline focus-visible:outline-none"
              >
                Inspect duplicates
              </button>
            </div>
          </CardContent>
        </Card>
      </section>

      <section className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-7">
          <CardHeader>
            <CardTitle>Largest Files Preview (Sample)</CardTitle>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("large-files")}>
              Open Large Files
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </CardHeader>
          <CardContent className="p-0">
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>File</TableHeaderCell>
                  <TableHeaderCell>Size</TableHeaderCell>
                  <TableHeaderCell>Modified</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {largestFiles.slice(0, 4).map((file) => (
                  <TableRow key={file.file_id}>
                    <TableCell>
                      <div className="font-medium text-slate-100">{file.name}</div>
                      <div className="min-w-44 max-w-md wrap-anywhere font-mono text-[11px] text-slate-400">
                        {file.path}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap">
                      {formatBytes(file.size_bytes)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-slate-400">
                      {formatDateTime(file.modified_at)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle>Recent Scan History (Sample)</CardTitle>
            <Button variant="ghost" size="sm" onClick={() => onNavigate("history")}>
              Full History
              <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </CardHeader>
          <CardContent className="p-0">
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>Root</TableHeaderCell>
                  <TableHeaderCell>Status</TableHeaderCell>
                  <TableHeaderCell>Size</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {recentSessions.slice(0, 4).map((hist) => (
                  <TableRow key={hist.session_id}>
                    <TableCell>
                      <div className="min-w-32 max-w-[200px] wrap-anywhere font-mono text-[11px] text-slate-200">
                        {hist.root_path}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        #{hist.session_id} &middot; {formatNumber(hist.total_files)} files
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge tone={statusBadgeTone(hist.status)} className="uppercase">
                        {hist.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap">
                      {formatBytes(hist.total_size_bytes)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </section>
    </>
  );
}
