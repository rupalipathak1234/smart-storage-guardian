import { RotateCcw, Save, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import type { StorageGuardianClient } from "@/api/desktopClient";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { DemoBanner } from "@/components/ui/DemoBanner";
import { DEFAULT_THRESHOLD_SETTINGS } from "@/data/sampleData";
import type { RecommendationThresholdSettings } from "@/types/storage";

interface SettingsPageProps {
  client: StorageGuardianClient;
}

export function SettingsPage({ client }: SettingsPageProps) {
  const [form, setForm] = useState<RecommendationThresholdSettings>(DEFAULT_THRESHOLD_SETTINGS);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  useEffect(() => {
    void client.getSettings().then(setForm);
  }, [client]);

  const handleSave = async () => {
    const updated = await client.updateSettings(form);
    setForm(updated);
    setSavedNotice("Settings saved in Phase 7B mock adapter memory.");
  };

  const handleReset = async () => {
    const reset = await client.updateSettings({ ...DEFAULT_THRESHOLD_SETTINGS });
    setForm(reset);
    setSavedNotice("Restored default rule thresholds.");
  };

  return (
    <div className="space-y-4">
      <DemoBanner />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-7">
          <CardHeader>
            <div>
              <CardTitle>Recommendation &amp; Analysis Thresholds</CardTitle>
              <p className="text-[11px] text-slate-400">
                Configures deterministic rules passed to the Python engine in Phase 7D+.
              </p>
            </div>
            {savedNotice ? <Badge tone="success">{savedNotice}</Badge> : null}
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="block font-medium text-slate-300">Large File Threshold (MiB)</span>
                <input
                  type="number"
                  min={1}
                  value={form.largeFileMinMiB}
                  onChange={(e) =>
                    setForm({ ...form, largeFileMinMiB: Math.max(1, Number(e.target.value)) })
                  }
                  className="h-9 w-full rounded-md border border-[#2a3240] bg-[#0e1218] px-3 font-mono text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
                />
              </label>

              <label className="space-y-1">
                <span className="block font-medium text-slate-300">
                  Old File Age Threshold (Days, mtime)
                </span>
                <input
                  type="number"
                  min={1}
                  value={form.oldFileMinAgeDays}
                  onChange={(e) =>
                    setForm({ ...form, oldFileMinAgeDays: Math.max(1, Number(e.target.value)) })
                  }
                  className="h-9 w-full rounded-md border border-[#2a3240] bg-[#0e1218] px-3 font-mono text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
                />
              </label>

              <label className="space-y-1">
                <span className="block font-medium text-slate-300">
                  Heavy Category Min Share (%)
                </span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={form.heavyCategoryMinSharePercent}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      heavyCategoryMinSharePercent: Math.min(
                        100,
                        Math.max(1, Number(e.target.value)),
                      ),
                    })
                  }
                  className="h-9 w-full rounded-md border border-[#2a3240] bg-[#0e1218] px-3 font-mono text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
                />
              </label>

              <label className="space-y-1">
                <span className="block font-medium text-slate-300">
                  Heavy Folder Min Share (%)
                </span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={form.heavyFolderMinSharePercent}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      heavyFolderMinSharePercent: Math.min(100, Math.max(1, Number(e.target.value))),
                    })
                  }
                  className="h-9 w-full rounded-md border border-[#2a3240] bg-[#0e1218] px-3 font-mono text-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/70"
                />
              </label>
            </div>

            <label className="flex cursor-pointer items-center gap-2 rounded border border-[#202632] bg-[#10141b] px-3 py-2.5">
              <input
                type="checkbox"
                checked={form.includeDuplicatesInRecommendations}
                onChange={(e) =>
                  setForm({ ...form, includeDuplicatesInRecommendations: e.target.checked })
                }
                className="h-3.5 w-3.5 rounded border-slate-600 bg-slate-900 accent-sky-500"
              />
              <span className="text-slate-200">
                Include Phase 5 duplicate detection inside recommendation generation
              </span>
            </label>

            <div className="flex items-center justify-end gap-2 pt-2">
              <Button variant="secondary" onClick={() => void handleReset()}>
                <RotateCcw className="h-3.5 w-3.5" />
                Reset Defaults
              </Button>
              <Button variant="primary" onClick={() => void handleSave()}>
                <Save className="h-3.5 w-3.5" />
                Apply Settings
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle>Desktop Runtime &amp; Privacy Boundaries</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-xs text-slate-300">
            <div className="rounded border border-[#222833] bg-[#0e1218] p-3">
              <div className="text-[11px] text-slate-400">Active IPC Adapter</div>
              <div className="mt-0.5 font-mono text-slate-100">{client.runtimeLabel}</div>
            </div>
            <div className="rounded border border-[#222833] bg-[#0e1218] p-3">
              <div className="text-[11px] text-slate-400">SQLite Location (Phase 7D)</div>
              <div className="mt-0.5 font-mono text-slate-200">
                %LOCALAPPDATA%\SmartStorageGuardian\ssg.db
              </div>
            </div>
            <div className="flex items-start gap-2 rounded border border-emerald-500/30 bg-emerald-950/20 p-3 text-[11px] text-emerald-200/90">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
              <span>
                Frontend never invokes Node.js fs, Browser File System Access APIs, or external HTTP
                endpoints. All file inspection remains strictly read-only in Python/Rust.
              </span>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
