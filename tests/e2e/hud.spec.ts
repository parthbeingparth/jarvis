import { test, expect } from '@playwright/test';
import path from 'path';
import fs from 'fs';
import os from 'os';

const SCREENSHOTS_DIR = path.join(__dirname, '../../screenshots');
const E2E_HOME = path.join(os.homedir(), '.jarvis-e2e');
const CONFIG_FILE = path.join(E2E_HOME, 'config.json');
const SESSIONS_DIR = path.join(E2E_HOME, 'sessions');

test.beforeEach(() => {
  fs.mkdirSync(E2E_HOME, { recursive: true });
  if (fs.existsSync(CONFIG_FILE)) fs.unlinkSync(CONFIG_FILE);
  if (fs.existsSync(SESSIONS_DIR)) {
    fs.readdirSync(SESSIONS_DIR).forEach((f) => fs.unlinkSync(path.join(SESSIONS_DIR, f)));
  }
});

test.describe('JARVIS HUD @screenshot', () => {
  test('boot sequence displays and completes', async ({ page }) => {
    await page.goto('/?test=1');
    await expect(page.getByTestId('jarvis-app')).toBeVisible({ timeout: 10000 });

    const boot = page.getByTestId('boot-sequence');
    const bootVisible = await boot.isVisible().catch(() => false);
    if (bootVisible) {
      await expect(boot.getByText('J.A.R.V.I.S')).toBeVisible();
      await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '01-boot-sequence.png'), fullPage: true });
    }

    await expect(page.getByTestId('onboarding-modal')).toBeVisible({ timeout: 10000 });
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '02-onboarding.png'), fullPage: true });
  });

  test('onboarding flow sets user name', async ({ page }) => {
    await page.goto('/?test=1');
    await completeOnboarding(page);

    await expect(page.getByTestId('user-greeting')).toContainText('TONY', { timeout: 5000 });
    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '03-ready-state.png'), fullPage: true });
  });

  test('main HUD components render after onboarding', async ({ page }) => {
    await page.goto('/?test=1');
    await completeOnboarding(page);

    await expect(page.getByTestId('jarvis-core')).toBeVisible();
    await expect(page.getByTestId('command-panel')).toBeVisible();
    await expect(page.getByTestId('mute-button')).toBeVisible();
    await expect(page.getByTestId('system-vitals')).toBeVisible();
    await expect(page.getByTestId('input-bar')).toBeVisible();
    await expect(page.getByTestId('voice-waveform')).toBeVisible();

    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '04-hud-components.png'), fullPage: true });
  });

  test('secure integrations and wake settings are available', async ({ page }) => {
    await page.goto('/?test=1');
    await completeOnboarding(page);

    await page.getByTestId('settings-button').click();
    await expect(page.getByTestId('settings-panel')).toBeVisible();
    await expect(page.getByTestId('wake-toggle')).toBeVisible();
    await page.screenshot({
      path: path.join(SCREENSHOTS_DIR, '05-secure-settings.png'),
      fullPage: true,
    });
  });

  test('chat interaction with weather query', async ({ page }) => {
    await page.goto('/?test=1');
    await completeOnboarding(page);

    await page.getByTestId('chat-input').fill("What's the weather today?");
    await page.getByTestId('send-button').click();

    await expect(page.getByTestId('latest-reply')).toBeVisible({ timeout: 30000 });
    await expect(page.getByTestId('latest-reply')).not.toBeEmpty();

    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '05-weather-response.png'), fullPage: true });
  });

  test('weather follow-up for another city', async ({ page }) => {
    await page.goto('/?test=1');
    await completeOnboarding(page);

    const reply = page.getByTestId('latest-reply');

    await page.getByTestId('chat-input').fill("What's the weather in London?");
    await page.getByTestId('send-button').click();
    await expect(reply).toContainText(/london|°c|cloudy|clear|humidity/i, { timeout: 30000 });

    await page.getByTestId('chat-input').fill('How about Tokyo?');
    await page.getByTestId('send-button').click();
    await expect(reply).toContainText(/tokyo|°c|cloudy|clear|humidity/i, { timeout: 30000 });

    await page.screenshot({ path: path.join(SCREENSHOTS_DIR, '06-weather-followup.png'), fullPage: true });
  });
});

async function completeOnboarding(page: import('@playwright/test').Page) {
  const modal = page.getByTestId('onboarding-modal');
  await expect(modal).toBeVisible({ timeout: 10000 });
  await page.getByTestId('onboarding-name-input').fill('Tony');
  await page.getByTestId('onboarding-submit').click();
  await expect(modal).toBeHidden({ timeout: 5000 });
  await expect(page.getByTestId('user-greeting')).toBeVisible({ timeout: 5000 });
}
