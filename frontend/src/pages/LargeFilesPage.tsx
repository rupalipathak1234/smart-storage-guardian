import { Eye, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import { Dialog } from "@/components/ui/Dialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeaderCell,
  TableRow,
} from "@/components/ui/Table";
import { formatBytes, formatDateTime, formatPercent } from "@/utils/format";
import type { LargestFileEntry, SessionSnapshotData } from "@/types/storage";

interface LargeFilesPageProps {
  snapshot: SessionSnapshotData;
}

export function LargeFilesPage({ snapshot }: LargeFilesPageProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [minGiB, setMinGiB] = useState<number>(1);
  const [inspected, setInspected] = useState<LargestFileEntry | null>(null);

  const filtered = useMemo(() => {
    const query = searchTerm.trim().toLowerCase();
    const minBytes = minGiB * 1024 * 1024 * 1024;
    return snapshot.largestFiles.filter((file) => {
      if (file.size_bytes < minBytes) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        file.name.toLowerCase().includes(query) ||
        file.path.toLowerCase().includes(query) ||
        file.extension.toLowerCase().includes(query)
      );
    });
  }, [snapshot.largestFiles, searchTerm, minGiB]);

  return (
    <div className="space-y-4">
      <DemoBanner />

      <Card>
        <CardHeader className="flex-wrap">
          <div>
            <CardTitle>Largest Observed Files (Sample)</CardTitle>
            <p className="text-[11px] text-slate-400">
              Large file size highlights storage impact for review; it never implies a file is
              unnecessary.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute top-2.5 left-2.5 h-3.5 w-3.5 text-slate-500" />
              <input
                type="text"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Filter by name or path..."
                aria-label="Filter large files"
                className="h-8 rounded-md border border-[#2a3240] bg-[#0e1218] pr-3 pl-8 text-xs text-slate-200 placeholder:text-slate-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
              />
            </div>
            <select
              value={minGiB}
              onChange={(e) => setMinGiB(Number(e.target.value))}
              aria-label="Minimum size filter"
              className="h-8 rounded-md border border-[#2a3240] bg-[#0e1218] px-2.5 text-xs text-slate-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
            >
              <option value={0}>All sample files</option>
              <option value={1}>&ge; 1 GiB</option>
              <option value={5}>&ge; 5 GiB</option>
              <option value={10}>&ge; 10 GiB</option>
            </select>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>File Name &amp; Path</TableHeaderCell>
                <TableHeaderCell>Extension</TableHeaderCell>
                <TableHeaderCell>Size</TableHeaderCell>
                <TableHeaderCell>Share</TableHeaderCell>
                <TableHeaderCell>Modified</TableHeaderCell>
                <TableHeaderCell className="text-right">Action</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {filtered.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={6} className="py-8 text-center text-slate-400">
                    No sample files match the selected size or text filter.
                  </TableCell>
                </TableRow>
              ) : (
                filtered.map((file) => {
                  const share =
                    snapshot.session.total_size_bytes > 0
                      ? file.size_bytes / snapshot.session.total_size_bytes
                      : 0;
                  return (
                    <TableRow key={file.file_id}>
                      <TableCell>
                        <div className="font-medium text-slate-100">{file.name}</div>
                        <div className="min-w-52 max-w-lg wrap-anywhere font-mono text-[11px] text-slate-400">
                          {file.path}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge tone="neutral">{file.extension || "<none>"}</Badge>
                      </TableCell>
                      <TableCell className="font-mono whitespace-nowrap font-medium">
                        {formatBytes(file.size_bytes)}
                      </TableCell>
                      <TableCell className="font-mono text-slate-400">
                        {formatPercent(share)}
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-slate-400">
                        {formatDateTime(file.modified_at)}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setInspected(file)}
                        >
                          <Eye className="h-3.5 w-3.5" />
                          Inspect
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Dialog
        open={inspected !== null}
        onClose={() => setInspected(null)}
        title={inspected?.name ?? "File Metadata"}
        subtitle="Read-only snapshot inspection (no file mutation actions)"
        footer={
          <Button variant="secondary" onClick={() => setInspected(null)}>
            Close
          </Button>
        }
      >
        {inspected ? (
          <dl className="space-y-3 text-xs">
            <div>
              <dt className="text-slate-400">Observed Path</dt>
              <dd className="mt-0.5 break-all rounded border border-[#222833] bg-[#0e1218] p-2 font-mono text-slate-200">
                {inspected.path}
              </dd>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <dt className="text-slate-400">Observed Size</dt>
                <dd className="mt-0.5 font-mono font-semibold text-slate-100">
                  {formatBytes(inspected.size_bytes)} ({inspected.size_bytes.toLocaleString()} B)
                </dd>
              </div>
              <div>
                <dt className="text-slate-400">Observed Modified Time</dt>
                <dd className="mt-0.5 text-slate-200">{formatDateTime(inspected.modified_at)}</dd>
              </div>
            </div>
            <p className="rounded border border-sky-500/25 bg-sky-950/20 p-2.5 text-[11px] text-sky-200/90">
              Consider reviewing this file in Windows Explorer or your archive workflow if storage
              space is constrained. Smart Storage Guardian never deletes files automatically.
            </p>
          </dl>
        ) : null}
      </Dialog>
    </div>
  );
}
