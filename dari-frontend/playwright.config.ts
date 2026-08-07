import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.BROWSER_TEST_BASE_URL;
if (!baseURL) {
  throw new Error(
    "BROWSER_TEST_BASE_URL is required. Run `bun run test:browser` to start the isolated stack.",
  );
}

export default defineConfig({
  testDir: "./browser-tests",
  testMatch: "**/*.pw.ts",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 45_000,
  expect: { timeout: 10_000 },
  outputDir: "browser-test-results",
  reporter: [
    ["list"],
    ["html", { outputFolder: "playwright-report", open: "never" }],
  ],
  use: {
    ...devices["Desktop Chrome"],
    baseURL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    launchOptions: {
      args: ["--host-resolver-rules=MAP host.docker.internal 127.0.0.1"],
    },
  },
});
