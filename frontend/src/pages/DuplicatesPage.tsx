import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Link2 } from "lucide-react";
import { Fragment, useState } from "react";
import { Badge } from "@/components/ui/Badge";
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
import { formatBytes, formatDateTime } from "@/utils/format";
import type { SessionSnapshotData } from "@/types/storage";

interface DuplicatesPageProps {
  snapshot: SessionSnapshotData;
}

export function DuplicatesPage({ snapshot }: DuplicatesPageProps) {
  const { duplicates } = snapshot;
  const [expandedSha, setExpandedSha] = useState<string | null>(
    duplicates.duplicate_groups[0]?.sha256 ?? null,
  );

  const groups = [...duplicates.duplicate_groups, ...duplicates.hard_link_only_groups];
  const verifiedGroups = duplicates.duplicate_groups.filter(
    (group) => !group.has_unknown_physical_identity,
  );
  const verifiedSavingsTotal = verifiedGroups.reduce(
    (sum, group) => sum + group.estimated_duplicate_bytes,
    0,
  );

  return (
    <div className="space-y-4">
      <DemoBanner />

      <section className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <Card>
          <CardContent>
            <div className="text-[11px] font-medium text-slate-400 uppercase">
              Duplicate Groups (Sample)
            </div>
            <div className="mt-1 text-xl font-semibold text-slate-100">
              {duplicates.duplicate_group_count}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              Hard-link-only groups excluded from savings · {duplicates.hard_link_only_group_count}
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent>
            <div className="text-[11px] font-medium text-slate-400 uppercase">
              Potential Savings (Verified IDs)
            </div>
            <div className="mt-1 font-mono text-xl font-semibold text-emerald-300">
              {verifiedGroups.length === 0 && duplicates.duplicate_groups.length > 0
                ? "Unknown"
                : formatBytes(verifiedSavingsTotal)}
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              Excludes unverified identities and hard-link-only groups
            </div>
          </CardContent>
        </Card>
        <Card>
          <CardContent>
            <div className="text-[11px] font-medium text-slate-400 uppercase">
              Uncertain Physical Identity
            </div>
            <div className="mt-1 text-xl font-semibold text-amber-300">
              {duplicates.unknown_physical_identity_files} paths
            </div>
            <div className="mt-1 text-[11px] text-slate-400">
              Conservative mode: savings omitted where st_dev/st_ino unavailable
            </div>
          </CardContent>
        </Card>
      </section>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>SHA-256 Content Matches (Read-Only Review)</CardTitle>
            <p className="text-[11px] text-slate-400">{duplicates.disclaimer}</p>
          </div>
          <Badge tone="neutral">No Automatic Deletion</Badge>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>Group Sample &amp; SHA-256</TableHeaderCell>
                <TableHeaderCell>Physical Identity</TableHeaderCell>
                <TableHeaderCell>Paths / Copies</TableHeaderCell>
                <TableHeaderCell>File Size</TableHeaderCell>
                <TableHeaderCell>Potential Savings</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {groups.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={5} className="py-8 text-center text-slate-400">
                    No duplicate groups recorded in this sample snapshot.
                  </TableCell>
                </TableRow>
              ) : (
                groups.map((group) => {
                  const isExpanded = expandedSha === group.sha256;
                  const leadName = group.entries[0]?.name ?? group.sha256.slice(0, 12);

                  return (
                    <Fragment key={group.sha256}>
                      <TableRow
                        onClick={() => setExpandedSha(isExpanded ? null : group.sha256)}
                        className="cursor-pointer"
                      >
                        <TableCell>
                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            className="flex cursor-pointer items-center gap-2 text-left"
                          >
                            {isExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                            )}
                            <span>
                              <span className="font-medium text-slate-100">{leadName}</span>
                              <span className="block font-mono text-[11px] text-slate-500">
                                sha256: {group.sha256.slice(0, 16)}...
                              </span>
                            </span>
                          </button>
                        </TableCell>
                        <TableCell>
                          {group.has_unknown_physical_identity ? (
                            <Badge tone="warning">
                              <AlertTriangle className="h-3 w-3" />
                              Uncertain Identity
                            </Badge>
                          ) : (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Badge tone="success">
                                <CheckCircle2 className="h-3 w-3" />
                                Verified ID
                              </Badge>
                              {group.has_hard_links ? (
                                <Badge tone="info">
                                  <Link2 className="h-3 w-3" />
                                  {group.distinct_physical_copies === 1 ? "Hard links only" : "Includes hard links"}
                                </Badge>
                              ) : null}
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="font-mono">
                          {group.total_path_count} paths &middot;{" "}
                          {group.has_unknown_physical_identity
                            ? "Physical count unknown"
                            : `${group.distinct_physical_copies} physical file${group.distinct_physical_copies === 1 ? "" : "s"}`}
                        </TableCell>
                        <TableCell className="font-mono whitespace-nowrap">
                          {formatBytes(group.file_size_bytes)}
                        </TableCell>
                        <TableCell className="font-mono whitespace-nowrap">
                          {group.has_unknown_physical_identity ? (
                            <span className="text-amber-300">Unknown</span>
                          ) : (
                            <span className="text-emerald-300">
                              {group.estimated_duplicate_bytes === 0
                                ? "0 B"
                                : `Up to ${formatBytes(group.estimated_duplicate_bytes)}`}
                            </span>
                          )}
                        </TableCell>
                      </TableRow>

                      {isExpanded ? (
                        <TableRow key={`${group.sha256}-details`} className="bg-[#0e1218]">
                          <TableCell colSpan={5} className="px-6 py-3">
                            <div className="space-y-1.5">
                              <div className="text-[11px] font-medium text-slate-400">
                                Observed File Paths (inspect manually; delete actions are excluded):
                              </div>
                              {group.entries.map((entry) => (
                                <div
                                  key={entry.file_id}
                                  className="flex flex-wrap items-center justify-between gap-2 rounded border border-[#202632] bg-[#131821] px-3 py-2 text-[11px]"
                                >
                                  <span className="font-mono wrap-anywhere text-slate-200">{entry.path}</span>
                                  <div className="flex items-center gap-3 text-slate-400">
                                    <span>
                                      {entry.physical_identity_known
                                        ? `dev=${entry.device_id} ino=${entry.inode} nlink=${entry.nlink}`
                                        : "physical ID unavailable"}
                                    </span>
                                    <span>{formatDateTime(entry.modified_at)}</span>
                                  </div>
                                </div>
                              ))}
                            </div>
                          </TableCell>
                        </TableRow>
                      ) : null}
                    </Fragment>
                  );
                })
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
