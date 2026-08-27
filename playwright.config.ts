import { defineConfig, devices } from '@playwright/test';
import os from 'os';
import path from 'path';

const E2E_HOME = path.join(os.homedir(), '.jarvis-e2e');
const E2E_PORT = 8766;

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 1,
  workers: 1,
  reporter: [['html', { open: 'never' }], ['list']],
  outputDir: 'test-results',
  use: {
    baseURL: 'http://localhost:5174',
    trace: 'on-first-retry',
    screenshot: 'on',
    video: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    {
      // Dedicated home + port so Playwright never rewrites ~/.jarvis or floods
      // the live Desktop HUD with TestUser/Tony onboarding broadcasts.
      command: `cd apps/orchestrator && JARVIS_HOME="${E2E_HOME}" PYTHONPATH=../../packages/jarvis-core:. ../../.venv/bin/python -m uvicorn jarvis_orchestrator.main:app --port ${E2E_PORT}`,
      port: E2E_PORT,
      reuseExistingServer: false,
      timeout: 30000,
      env: {
        ...process.env,
        JARVIS_HOME: E2E_HOME,
      },
    },
    {
      command: 'cd apps/hud && npm run dev',
      port: 5174,
      reuseExistingServer: false,
      timeout: 30000,
    },
  ],
});
