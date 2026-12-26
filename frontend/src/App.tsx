import { Link, Navigate, Route, Routes } from "react-router-dom";
import { ThemeToggle } from "./components/ThemeToggle";
import { DEFAULT_APP_NAME } from "./lib/config";
import { HomePage } from "./pages/HomePage";
import { SettingsPage } from "./pages/SettingsPage";
import { AuthErrorNotice } from "./features/auth/AuthErrorNotice";
import { RequireAuth } from "./features/auth/RequireAuth";
import { useMeQuery } from "./features/auth/useMe";
import { AddOpportunityPage } from "./features/tracker/AddOpportunityPage";
import { DashboardPage } from "./features/tracker/DashboardPage";
import { EditOpportunityPage } from "./features/tracker/EditOpportunityPage";
import { OpportunityDetailPage } from "./features/tracker/OpportunityDetailPage";

function RootPage() {
  const meQuery = useMeQuery();
  if (meQuery.data) {
    return <DashboardPage />;
  }
  return <HomePage />;
}

const navLinkClass =
  "rounded-md px-2.5 py-1.5 text-sm font-medium text-stone-700 transition-colors hover:bg-stone-100 hover:text-stone-900 dark:text-stone-300 dark:hover:bg-stone-800 dark:hover:text-stone-100";

export function App() {
  const meQuery = useMeQuery();
  const signedIn = Boolean(meQuery.data);

  return (
    <div className="min-h-screen bg-stone-50 text-stone-900 dark:bg-stone-950 dark:text-stone-100">
      <header className="border-b border-stone-200 bg-white dark:border-stone-800 dark:bg-stone-900">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Link
            to="/"
            className="text-sm font-semibold tracking-tight text-stone-900 dark:text-stone-100"
          >
            {DEFAULT_APP_NAME}
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            {signedIn ? (
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium text-stone-900 dark:text-stone-100">
                  {meQuery.data?.display_name || meQuery.data?.email}
                </span>
                <span className="text-xs text-stone-500 dark:text-stone-400">
                  {meQuery.data?.email}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    fetch("/api/v1/auth/logout", {
                      method: "POST",
                      credentials: "include",
                    }).then(() => {
                      meQuery.refetch();
                    });
                  }}
                  className="rounded-md border border-stone-300 bg-stone-50 px-2.5 py-1 text-xs font-medium text-stone-700 transition-colors hover:bg-stone-100 dark:border-stone-700 dark:bg-stone-800 dark:text-stone-200 dark:hover:bg-stone-700"
                >
                  Sign out
                </button>
              </div>
            ) : null}
            <ThemeToggle />
          </div>
          {signedIn ? (
            <nav aria-label="Primary" className="flex items-center gap-1">
              <Link to="/" className={navLinkClass}>
                Dashboard
              </Link>
              <Link to="/opportunities/new" className={navLinkClass}>
                Add
              </Link>
              <Link to="/settings" className={navLinkClass}>
                Settings
              </Link>
            </nav>
          ) : null}
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8 sm:px-6">
        <AuthErrorNotice />
        <Routes>
          <Route path="/" element={<RootPage />} />
          <Route
            path="/opportunities/new"
            element={
              <RequireAuth>
                <AddOpportunityPage />
              </RequireAuth>
            }
          />
          <Route
            path="/opportunities/:opportunityId"
            element={
              <RequireAuth>
                <OpportunityDetailPage />
              </RequireAuth>
            }
          />
          <Route
            path="/opportunities/:opportunityId/edit"
            element={
              <RequireAuth>
                <EditOpportunityPage />
              </RequireAuth>
            }
          />
          <Route
            path="/settings"
            element={
              <RequireAuth>
                <SettingsPage />
              </RequireAuth>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
