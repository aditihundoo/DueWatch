import { defineConfig } from "vitest/config";

export default defineConfig({
  esbuild: {
    jsx: "automatic",
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/lib/test-setup.ts",
    include: ["src/**/*.test.{ts,tsx}", "functions/**/*.test.ts"],
  },
});
