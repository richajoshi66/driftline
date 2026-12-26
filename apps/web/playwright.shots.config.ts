import { defineConfig, devices } from "@playwright/test";

// `npm run screenshots`: the README's pictures, from the same recorded API the
// journeys use, written to docs/screenshots. Not part of CI.
const port = Number(process.env.E2E_PORT ?? 4173);
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "shots",
  reporter: "list",
  use: { ...devices["Desktop Chrome"], baseURL, reducedMotion: "reduce" },
  webServer: {
    command: `npm run build && npx vite preview --host 127.0.0.1 --port ${port} --strictPort`,
    url: baseURL,
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
