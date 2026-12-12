import { defineConfig } from "@playwright/test";

// Smoke test only (make test-e2e): the API (:28000) and the front (:3000) must be running.
export default defineConfig({
  testDir: "tests/e2e",
  timeout: 120_000,
  expect: { timeout: 20_000 }, // dev server compiles each route on first visit
  use: { baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000", trace: "retain-on-failure" },
  reporter: "list",
});
