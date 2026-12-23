import { useEffect, useState } from "react";
import type { SessionSnapshot } from "@/api/desktopClient";
import { desktopClient } from "@/api/mockAdapter";
import { DemoBanner } from "@/components/ui/DemoBanner";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopHeader } from "@/components/layout/TopHeader";
import { SAMPLE_SESSIONS } from "@/data/sampleData";
import { useScan } from "@/hooks/useScan";
import { AnalyticsPage } from "@/pages/AnalyticsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DuplicatesPage } from "@/pages/DuplicatesPage";
import { LargeFilesPage } from "@/pages/LargeFilesPage";
import { RecommendationsPage } from "@/pages/RecommendationsPage";
import { ScanHistoryPage } from "@/pages/ScanHistoryPage";
import { ScanPage } from "@/pages/ScanPage";
import { SettingsPage } from "@/pages/SettingsPage";
import type { PageId, ScanSessionSummary } from "@/types/storage";

export function App() {
  const [activePage, setActivePage] = useState<PageId>("dashboard");
  const [sessions, setSessions] = useState<ScanSessionSummary[]>(SAMPLE_SESSIONS);
  const [activeSession, setActiveSession] = useState(SAMPLE_SESSIONS[0]);
  const activeSessionId = activeSession.session_id;
  const [result, setResult] = useState<SessionSnapshot | null>();
  const loaded = result && result.session.session_id !== activeSessionId ? null : result;
  const snapshot = loaded?.details;
  const needsDetails = ["analytics", "large-files", "duplicates", "recommendations"].includes(activePage);

  useEffect(() => {
    let mounted = true;
    void Promise.all([
      desktopClient.listSessions(),
      desktopClient.getSessionSnapshot(activeSessionId),
    ]).then(([sessionList, loadedSnapshot]) => {
      if (!mounted) {
        return;
      }
      setSessions(sessionList);
      setResult(loadedSnapshot);
    }).catch(() => {
      if (mounted) setResult(null);
    });
    return () => {
      mounted = false;
    };
  }, [activeSessionId]);

  const selectSession = (session: ScanSessionSummary) => {
    if (session.session_id === activeSessionId) return;
    setResult(undefined);
    setActiveSession(session);
  };

  const handleScanRecorded = (session: ScanSessionSummary) => {
    setSessions((prev) => [session, ...prev]);
    if (session.status === "completed") {
      selectSession(session);
    }
  };

  const scan = useScan(desktopClient, handleScanRecorded);

  const handleSelectSession = (sessionId: number) => {
    const session = sessions.find((item) => item.session_id === sessionId);
    if (session?.status !== "completed") return;
    selectSession(session);
    setActivePage("dashboard");
  };

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#0c0f14] text-slate-200">
      <Sidebar
        activePage={activePage}
        onNavigate={setActivePage}
        recommendationCount={snapshot?.recommendations.recommendation_count ?? 0}
        duplicateGroupCount={snapshot?.duplicates.duplicate_group_count ?? 0}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopHeader
          activePage={activePage}
          activeSession={activeSession}
          isDemoMode={desktopClient.isDemoMode}
          onNavigateToScan={() => setActivePage("scan")}
        />

        <main className="min-w-0 flex-1 overflow-y-auto p-5 wrap-anywhere">
          <div className="mx-auto max-w-7xl">
            {(needsDetails && !snapshot) || (activePage === "dashboard" && !loaded) ? (
              <DemoBanner
                detail={
                  loaded === undefined
                    ? "Loading snapshot…"
                    : loaded === null
                      ? `Snapshot #${activeSessionId} is unavailable.`
                      : `Detailed results are unavailable for simulated scan #${activeSessionId}. See Dashboard for the scan summary.`
                }
              />
            ) : null}
            {activePage === "dashboard" && loaded ? (
              <DashboardPage
                snapshot={loaded}
                recentSessions={sessions}
                onNavigate={setActivePage}
              />
            ) : null}
            {activePage === "scan" ? (
              <ScanPage scan={scan} />
            ) : null}
            {activePage === "analytics" && snapshot ? <AnalyticsPage snapshot={snapshot} /> : null}
            {activePage === "large-files" && snapshot ? <LargeFilesPage snapshot={snapshot} /> : null}
            {activePage === "duplicates" && snapshot ? <DuplicatesPage snapshot={snapshot} /> : null}
            {activePage === "recommendations" && snapshot ? <RecommendationsPage snapshot={snapshot} /> : null}
            {activePage === "history" ? (
              <ScanHistoryPage
                sessions={sessions}
                activeSessionId={activeSessionId}
                onSelectSession={handleSelectSession}
              />
            ) : null}
            {activePage === "settings" ? <SettingsPage client={desktopClient} /> : null}
          </div>
        </main>
      </div>
    </div>
  );
}

export default App;
