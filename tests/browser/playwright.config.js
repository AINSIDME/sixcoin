// CI coverage for docs/wallet.html, run against a real Chromium instance.
// This is the counterpart, as a repeatable CI job, to the manual scripted
// browser passes recorded in docs/WALLET_TEST_REPORT.md and
// docs/WALLET_BROADCAST_VALIDATION_REPORT_2026-12-19.md -- see this
// directory's wallet.spec.js for what it actually exercises.
import { defineConfig } from '@playwright/test';

const DOCS_PORT = 4173;

export default defineConfig({
  testDir: '.',
  timeout: 60_000,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${DOCS_PORT}`,
  },
  webServer: {
    command: `python -m http.server ${DOCS_PORT} --directory ../../docs --bind 127.0.0.1`,
    url: `http://127.0.0.1:${DOCS_PORT}/wallet.html`,
    reuseExistingServer: false,
    timeout: 15_000,
  },
});

export const DOCS_PORT_EXPORT = DOCS_PORT;
