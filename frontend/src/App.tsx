import { Route, Routes } from "react-router-dom";
import { ThemeToggle } from "./components/ThemeToggle";
import { DEFAULT_APP_NAME } from "./lib/config";
import { HomePage } from "./pages/HomePage";

export function App() {
  return (
    <div className="min-h-screen bg-stone-50 text-stone-900 dark:bg-stone-950 dark:text-stone-100">
      <header className="border-b border-stone-200 bg-white dark:border-stone-800 dark:bg-stone-900">
        <div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3 sm:px-6">
          <a
            href="/"
            className="text-sm font-semibold tracking-tight text-stone-900 dark:text-stone-100"
          >
            {DEFAULT_APP_NAME}
          </a>
          <ThemeToggle />
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-4 py-10 sm:px-6">
        <Routes>
          <Route path="/" element={<HomePage />} />
        </Routes>
      </main>
    </div>
  );
}
