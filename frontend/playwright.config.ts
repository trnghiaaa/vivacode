import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { defineConfig, devices } from "@playwright/test";

/*
 * End-to-end tests (engineering guide 7.2, design section 16). They run
 * against the whole stack from `docker compose up`, which also seeds the demo
 * accounts, so start it first. Open the app at localhost, never 127.0.0.1:
 * FRONTEND_URL is http://localhost:3000 and the backend rejects any other
 * Origin.
 */
const here = path.dirname(fileURLToPath(import.meta.url));
const fakeAnswer = path.join(here, "tests/e2e/fixtures/answer.wav");
if (!existsSync(fakeAnswer)) {
  // Without the file Chromium's fake microphone only beeps, and the tests would still pass.
  throw new Error(`The fake microphone needs ${fakeAnswer}`);
}
const isCI = Boolean(process.env.CI);

export default defineConfig({
  testDir: "./tests/e2e",
  // The demo data is shared, so tests run one file at a time.
  fullyParallel: false,
  workers: 1,
  forbidOnly: isCI,
  retries: isCI ? 1 : 0,
  // The frontend runs `next dev` in Compose, so a page's first visit compiles it.
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: isCI
    ? [["github"], ["html", { open: "never" }]]
    : [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    navigationTimeout: 45_000,
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // A fake microphone that "speaks" answer.wav, and no permission prompt,
        // so the mic check and the voice viva run without a real mic.
        permissions: ["microphone"],
        launchOptions: {
          args: [
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
            `--use-file-for-fake-audio-capture=${fakeAnswer}`,
          ],
        },
      },
    },
  ],
});
