import { useEffect, useState } from "react";
import { desktopClient } from "@/api/mockAdapter";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopHeader } from "@/components/layout/TopHeader";
import { SAMPLE_SESSIONS, SAMPLE_SNAPSHOTS } from "@/data/sampleData";
import { AnalyticsPage } from "@/pages/AnalyticsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DuplicatesPage } from "@/pages/DuplicatesPage";
import { LargeFilesPage } from "@/pages/LargeFilesPage";
import { RecommendationsPage } from "@/pages/RecommendationsPage";
import { ScanHistoryPage } from "@/pages/ScanHistoryPage";
import { ScanPage } from "@/pages/ScanPage";
import { SettingsPage } from "@/pages/SettingsPage";
import type { PageId, ScanSessionSummary, SessionSnapshotData } from "@/types/storage";

export function App() {
  const [activePage, setActivePage] = useState<PageId>("dashboard");
  const [sessions, setSessions] = useState<ScanSessionSummary[]>(SAMPLE_SESSIONS);
  const [activeSessionId, setActiveSessionId] = useState<number>(104);
  const [snapshot, setSnapshot] = useState<SessionSnapshotData>(SAMPLE_SNAPSHOTS[104]);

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
      setSnapshot(loadedSnapshot);
    });
    return () => {
      mounted = false;
    };
  }, [activeSessionId]);

  const handleScanRecorded = (session: ScanSessionSummary) => {
    setSessions((prev) => [session, ...prev]);
    if (session.status === "completed") {
      setActiveSessionId(session.session_id);
    }
  };

  const handleSelectSession = (sessionId: number) => {
    setActiveSessionId(sessionId);
    setActivePage("dashboard");
  };

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#0c0f14] text-slate-200">
      <Sidebar
        activePage={activePage}
        onNavigate={setActivePage}
        recommendationCount={snapshot.recommendations.recommendation_count}
        duplicateGroupCount={snapshot.duplicates.duplicate_group_count}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopHeader
          activePage={activePage}
          activeSession={snapshot.session}
          isDemoMode={desktopClient.isDemoMode}
          onNavigateToScan={() => setActivePage("scan")}
        />

        <main className="flex-1 overflow-y-auto p-5">
          <div className="mx-auto max-w-7xl">
            {activePage === "dashboard" ? (
              <DashboardPage
                snapshot={snapshot}
                recentSessions={sessions}
                onNavigate={setActivePage}
              />
            ) : null}
            {activePage === "scan" ? (
              <ScanPage client={desktopClient} onScanRecorded={handleScanRecorded} />
            ) : null}
            {activePage === "analytics" ? <AnalyticsPage snapshot={snapshot} /> : null}
            {activePage === "large-files" ? <LargeFilesPage snapshot={snapshot} /> : null}
            {activePage === "duplicates" ? <DuplicatesPage snapshot={snapshot} /> : null}
            {activePage === "recommendations" ? <RecommendationsPage snapshot={snapshot} /> : null}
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
