import { Info } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import {
  DataTableContainer,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from "@/components/ui/Table";
import { formatBytes, formatDateTime, formatNumber, formatPercent } from "@/utils/format";
import type { SessionSnapshotData } from "@/types/storage";

interface AnalyticsPageProps {
  snapshot: SessionSnapshotData;
}

export function AnalyticsPage({ snapshot }: AnalyticsPageProps) {
  const { session, categories, folders, largestFiles, ageAnalysis } = snapshot;
  const maxAgeBytes = Math.max(1, ...ageAnalysis.buckets.map((b) => b.total_size_bytes));

  return (
    <div className="space-y-4">
      <DemoBanner />

      <section className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-6">
          <CardHeader>
            <CardTitle>File Categories (Sample)</CardTitle>
            <Badge tone="neutral">{categories.length} classes</Badge>
          </CardHeader>
          <CardContent className="p-0">
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>Category</TableHeaderCell>
                  <TableHeaderCell>Files</TableHeaderCell>
                  <TableHeaderCell>Total Size</TableHeaderCell>
                  <TableHeaderCell>Share</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {categories.map((cat) => (
                  <TableRow key={cat.category}>
                    <TableCell className="font-medium text-slate-100">{cat.category}</TableCell>
                    <TableCell className="font-mono">{formatNumber(cat.file_count)}</TableCell>
                    <TableCell className="font-mono">{formatBytes(cat.total_size_bytes)}</TableCell>
                    <TableCell className="w-36">
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 flex-1 overflow-hidden rounded bg-[#1e2430]">
                          <div
                            className="h-full bg-sky-500"
                            style={{ width: `${Math.round(cat.share_of_bytes * 100)}%` }}
                          />
                        </div>
                        <span className="w-10 text-right font-mono text-[11px] text-slate-400">
                          {formatPercent(cat.share_of_bytes)}
                        </span>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>

        <Card className="lg:col-span-6">
          <CardHeader>
            <div>
              <CardTitle>File Age Distribution (Modified Time Only)</CardTitle>
              <p className="text-[11px] text-slate-400">
                Computed from observed_modified_at; last_accessed is never treated as proof of use
              </p>
            </div>
            <Badge tone="info">
              {ageAnalysis.missing_timestamp_count} NULL mtime
            </Badge>
          </CardHeader>
          <CardContent className="space-y-3">
            {ageAnalysis.buckets.map((bucket) => {
              const widthPct = Math.max(
                2,
                Math.round((bucket.total_size_bytes / maxAgeBytes) * 100),
              );
              return (
                <div key={bucket.label} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-mono font-medium text-slate-200">{bucket.label}</span>
                    <span className="font-mono text-[11px] text-slate-400">
                      {formatBytes(bucket.total_size_bytes)} &middot;{" "}
                      {formatNumber(bucket.file_count)} files
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded bg-[#1e2430]">
                    <div className="h-full rounded bg-slate-400/70" style={{ width: `${widthPct}%` }} />
                  </div>
                </div>
              );
            })}
            <div className="flex items-center gap-2 rounded border border-[#232934] bg-[#10141b] px-3 py-2 text-[11px] text-slate-400">
              <Info className="h-3.5 w-3.5 shrink-0 text-sky-400" />
              <span>
                Files without modification timestamps: {ageAnalysis.missing_timestamp_count} (
                {formatBytes(ageAnalysis.missing_timestamp_size_bytes)}).
              </span>
            </div>
          </CardContent>
        </Card>
      </section>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Folder Storage Usage (Sample)</CardTitle>
            <p className="text-[11px] text-slate-400">
              Direct size counts only immediate files; Recursive subtree size includes descendants
              and must not be summed across parent and child rows.
            </p>
          </div>
          <Badge tone="neutral">{formatBytes(session.total_size_bytes)} Root Total</Badge>
        </CardHeader>
        <CardContent className="p-0">
          <DataTableContainer className="border-0">
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>Folder Path</TableHeaderCell>
                  <TableHeaderCell>Depth</TableHeaderCell>
                  <TableHeaderCell>Direct Files / Size</TableHeaderCell>
                  <TableHeaderCell>Recursive Files / Subtree Size</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {folders.map((folder) => (
                  <TableRow key={folder.folder_path}>
                    <TableCell className="font-mono text-[11px] text-slate-200">
                      {folder.folder_path}
                    </TableCell>
                    <TableCell className="font-mono text-slate-400">{folder.depth}</TableCell>
                    <TableCell className="font-mono whitespace-nowrap">
                      {formatNumber(folder.direct_file_count)} &middot;{" "}
                      {formatBytes(folder.direct_size_bytes)}
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap text-sky-300">
                      {formatNumber(folder.recursive_file_count)} &middot;{" "}
                      {formatBytes(folder.recursive_size_bytes)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </DataTableContainer>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Top Largest Files in Snapshot (Sample)</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>Name</TableHeaderCell>
                <TableHeaderCell>Ext</TableHeaderCell>
                <TableHeaderCell>Size</TableHeaderCell>
                <TableHeaderCell>Modified</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {largestFiles.map((file) => (
                <TableRow key={file.file_id}>
                  <TableCell>
                    <div className="font-medium text-slate-100">{file.name}</div>
                    <div className="font-mono text-[11px] text-slate-400">{file.path}</div>
                  </TableCell>
                  <TableCell className="font-mono text-slate-400">
                    {file.extension || "<none>"}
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
    </div>
  );
}
