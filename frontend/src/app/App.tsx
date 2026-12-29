import { Navigate, Route, Routes } from "react-router";
import { AppShell } from "@/app/AppShell";
import { AdminPage } from "@/features/admin/AdminPage";
import { LoginPage } from "@/features/auth/LoginPage";
import { SetupPage } from "@/features/auth/SetupPage";
import { useAuthMe, useSetupStatus } from "@/features/auth/useAuth";
import { DetailsPage } from "@/features/details/DetailsPage";
import { LibraryPage } from "@/features/library/LibraryPage";
import { NotePage } from "@/features/notes/NotePage";
import { ProjectPage } from "@/features/projects/ProjectPage";
import { ReaderPage } from "@/features/reader/ReaderPage";
import { SettingsPage } from "@/features/settings/SettingsPage";

export function App() {
  const setupQuery = useSetupStatus();
  const initialized = setupQuery.data?.initialized ?? true;
  const authQuery = useAuthMe(setupQuery.isSuccess && initialized);

  if (setupQuery.isPending) {
    return (
      <main className="flex min-h-screen items-center justify-center text-[13px] text-muted-foreground">
        正在连接服务...
      </main>
    );
  }

  if (setupQuery.isSuccess && !setupQuery.data.initialized) {
    return (
      <Routes>
        <Route path="/setup" element={<SetupPage />} />
        <Route path="*" element={<Navigate to="/setup" replace />} />
      </Routes>
    );
  }

  if (authQuery.isPending) {
    return (
      <main className="flex min-h-screen items-center justify-center text-[13px] text-muted-foreground">
        正在验证会话...
      </main>
    );
  }

  const auth = authQuery.data;
  if (!auth) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }

  return (
    <AppShell auth={auth}>
      <Routes>
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/papers/:docId" element={<DetailsPage />} />
        <Route path="/reader/:docId" element={<ReaderPage />} />
        <Route path="/projects/:projectId" element={<ProjectPage />} />
        <Route path="/notes/:noteId" element={<NotePage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route
          path="/admin"
          element={auth.user.role === "admin" ? <AdminPage /> : <Navigate to="/library" replace />}
        />
        <Route path="*" element={<Navigate to="/library" replace />} />
      </Routes>
    </AppShell>
  );
}
