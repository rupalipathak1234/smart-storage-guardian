import { Check } from "lucide-react";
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
import { formatBytes, formatDateTime, formatDuration, formatNumber } from "@/utils/format";
import type { ScanSessionSummary } from "@/types/storage";

interface ScanHistoryPageProps {
  sessions: ScanSessionSummary[];
  activeSessionId: number;
  onSelectSession: (sessionId: number) => void;
}

function toneForStatus(status: ScanSessionSummary["status"]): BadgeTone {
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

export function ScanHistoryPage({
  sessions,
  activeSessionId,
  onSelectSession,
}: ScanHistoryPageProps) {
  return (
    <div className="space-y-4">
      <DemoBanner />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Simulated Scan History</CardTitle>
            <p className="text-[11px] text-slate-400">
              Counts and sizes show discoveries up to the last progress update, including partial
              results. This sample history is kept in memory only.
            </p>
          </div>
          <Badge tone="neutral">{sessions.length} records</Badge>
        </CardHeader>
        <CardContent className="p-0">
          <Table>
            <TableHead>
              <tr>
                <TableHeaderCell>ID</TableHeaderCell>
                <TableHeaderCell>Root Directory</TableHeaderCell>
                <TableHeaderCell>Status</TableHeaderCell>
                <TableHeaderCell>Files / Folders</TableHeaderCell>
                <TableHeaderCell>Observed Size</TableHeaderCell>
                <TableHeaderCell>Duration</TableHeaderCell>
                <TableHeaderCell>Started</TableHeaderCell>
                <TableHeaderCell className="text-right">View</TableHeaderCell>
              </tr>
            </TableHead>
            <TableBody>
              {sessions.map((session) => {
                const isSelected = session.session_id === activeSessionId;
                const canInspect = session.status === "completed";
                return (
                  <TableRow key={session.session_id}>
                    <TableCell className="font-mono text-slate-400">
                      #{session.session_id}
                    </TableCell>
                    <TableCell>
                      <div className="font-mono text-[11px] text-slate-200">{session.root_path}</div>
                      {session.error_message ? (
                        <div className="mt-0.5 text-[11px] text-rose-300">
                          {session.error_message}
                        </div>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      <Badge tone={toneForStatus(session.status)} className="uppercase">
                        {session.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap">
                      {formatNumber(session.total_files)} / {formatNumber(session.total_folders)}
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap">
                      {formatBytes(session.total_size_bytes)}
                    </TableCell>
                    <TableCell className="font-mono whitespace-nowrap text-slate-400">
                      {formatDuration(session.duration_seconds)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-slate-400">
                      {formatDateTime(session.started_at)}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        size="sm"
                        variant={isSelected ? "primary" : "secondary"}
                        disabled={!canInspect}
                        onClick={() => onSelectSession(session.session_id)}
                      >
                        {isSelected ? (
                          <>
                            <Check className="h-3.5 w-3.5" />
                            Active
                          </>
                        ) : canInspect ? (
                          "Load Snapshot"
                        ) : (
                          "Incomplete"
                        )}
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
