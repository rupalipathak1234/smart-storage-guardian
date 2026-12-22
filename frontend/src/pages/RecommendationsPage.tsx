import { AlertCircle, Eye, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import { Dialog } from "@/components/ui/Dialog";
import { formatBytes, formatPercent } from "@/utils/format";
import type {
  Recommendation,
  RecommendationPriority,
  SessionSnapshotData,
} from "@/types/storage";

interface RecommendationsPageProps {
  snapshot: SessionSnapshotData;
}

const PRIORITY_TONE: Record<RecommendationPriority, BadgeTone> = {
  high: "warning",
  medium: "info",
  low: "neutral",
};

export function RecommendationsPage({ snapshot }: RecommendationsPageProps) {
  const { recommendations: report } = snapshot;
  const [priorityFilter, setPriorityFilter] = useState<"all" | RecommendationPriority>("all");
  const [selected, setSelected] = useState<Recommendation | null>(null);

  const visibleRecommendations = useMemo(() => {
    if (priorityFilter === "all") {
      return report.recommendations;
    }
    return report.recommendations.filter((rec) => rec.priority === priorityFilter);
  }, [report.recommendations, priorityFilter]);

  return (
    <div className="space-y-4">
      <DemoBanner />

      <Card>
        <CardHeader className="flex-wrap">
          <div>
            <CardTitle>Storage Review Recommendations (Sample)</CardTitle>
            <p className="text-[11px] text-slate-400">{report.methodology_note}</p>
          </div>
          <div className="flex items-center gap-1.5">
            {(["all", "high", "medium", "low"] as const).map((tier) => (
              <Button
                key={tier}
                size="sm"
                variant={priorityFilter === tier ? "primary" : "secondary"}
                onClick={() => setPriorityFilter(tier)}
                className="uppercase"
              >
                {tier}
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {visibleRecommendations.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">
              No recommendations match this priority filter.
            </div>
          ) : (
            visibleRecommendations.map((rec) => (
              <div
                key={rec.recommendation_id}
                className="rounded-lg border border-[#242b38] bg-[#10141c] p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge tone={PRIORITY_TONE[rec.priority]} className="uppercase">
                        {rec.priority} review priority
                      </Badge>
                      <Badge tone="neutral" className="uppercase">
                        {rec.category.replace(/_/g, " ")}
                      </Badge>
                      <Badge
                        tone={
                          rec.confidence === "high"
                            ? "success"
                            : rec.confidence === "medium"
                              ? "info"
                              : "warning"
                        }
                      >
                        Confidence: {rec.confidence}
                      </Badge>
                    </div>
                    <h3 className="text-sm font-semibold text-slate-100">{rec.title}</h3>
                    <p className="text-xs leading-relaxed text-slate-300">{rec.explanation}</p>
                  </div>

                  <div className="flex shrink-0 flex-col items-end gap-1.5 text-right">
                    <div className="font-mono text-xs text-slate-200">
                      Observed: {formatBytes(rec.total_observed_bytes)}
                    </div>
                    <div className="font-mono text-xs">
                      {rec.estimated_recoverable_bytes !== null ? (
                        <span className="text-emerald-300">
                          Potential recovery: up to {formatBytes(rec.estimated_recoverable_bytes)}
                        </span>
                      ) : (
                        <span className="text-slate-400">Potential recovery: N/A (None)</span>
                      )}
                    </div>
                    <Button variant="secondary" size="sm" onClick={() => setSelected(rec)}>
                      <Eye className="h-3.5 w-3.5" />
                      Inspect Evidence
                    </Button>
                  </div>
                </div>

                {rec.uncertainty_note ? (
                  <div className="mt-3 flex items-start gap-2 rounded border border-[#212834] bg-[#151a24] px-3 py-2 text-[11px] text-slate-400">
                    <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                    <span>{rec.uncertainty_note}</span>
                  </div>
                ) : null}
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <Dialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={selected?.title ?? "Recommendation Evidence"}
        subtitle="Read-only explainability evidence & observed paths"
        footer={
          <Button variant="secondary" onClick={() => setSelected(null)}>
            Close
          </Button>
        }
      >
        {selected ? (
          <div className="space-y-4 text-xs">
            <div className="grid grid-cols-2 gap-3 rounded-md border border-[#222833] bg-[#0e1218] p-3">
              <div>
                <div className="text-slate-400">Rule</div>
                <div className="mt-0.5 font-mono text-slate-200">{selected.evidence.rule_name}</div>
              </div>
              <div>
                <div className="text-slate-400">Threshold</div>
                <div className="mt-0.5 font-mono text-slate-200">
                  {selected.evidence.threshold_description}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Observed Share</div>
                <div className="mt-0.5 font-mono text-slate-200">
                  {formatPercent(selected.evidence.share_of_scanned_bytes)}
                </div>
              </div>
              <div>
                <div className="text-slate-400">Recoverable Estimate</div>
                <div className="mt-0.5 font-mono text-slate-200">
                  {selected.estimated_recoverable_bytes !== null
                    ? formatBytes(selected.estimated_recoverable_bytes)
                    : "None (depends on user review)"}
                </div>
              </div>
            </div>

            {selected.affected_paths.length > 0 ? (
              <div>
                <div className="mb-1.5 font-medium text-slate-300">Affected Paths</div>
                <div className="space-y-1.5">
                  {selected.affected_paths.map((p) => (
                    <div
                      key={p}
                      className="break-all rounded border border-[#222833] bg-[#0e1218] px-2.5 py-1.5 font-mono text-[11px] text-slate-200"
                    >
                      {p}
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            <div className="flex items-center gap-2 rounded border border-emerald-500/25 bg-emerald-950/20 px-3 py-2 text-[11px] text-emerald-200/90">
              <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-400" />
              <span>
                Priority reflects storage-review importance only. Consider whether these files are
                still needed before acting manually outside Smart Storage Guardian.
              </span>
            </div>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
