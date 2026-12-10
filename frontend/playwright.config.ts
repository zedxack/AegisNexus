import { defineConfig } from "@playwright/test";

// Runs against the REAL stack (scripts/e2e-frontend.sh starts faults, users, Telegram-off profile).
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 12 * 60_000, // waiting for a real detection + dry-run takes minutes
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "https://localhost:8443",
    // The browser image has no tool to import the local CA. scripts/e2e-frontend.sh has already verified
    // the certificate chain with curl --cacert (and set this flag only then); see docs/security.md.
    ignoreHTTPSErrors: process.env.E2E_IGNORE_TLS === "1",
    trace: "retain-on-failure",
    locale: "uz-UZ",
    timezoneId: "Asia/Tashkent",
  },
  projects: [
    { name: "desktop", testMatch: /desktop\.spec\.ts/, use: { viewport: { width: 1440, height: 900 } } },
    // `make e2e-assistant` only: needs the real local model
    { name: "assistant", testMatch: /assistant\.spec\.ts/, use: { viewport: { width: 1440, height: 900 } } },
    { name: "phone", testMatch: /phone\.spec\.ts/, use: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true } },
  ],
});
