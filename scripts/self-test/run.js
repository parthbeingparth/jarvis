#!/usr/bin/env node
/**
 * JARVIS self-test runner — runs unit + E2E tests and captures screenshots.
 */
import { execSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '../..');
const SCREENSHOTS = path.join(ROOT, 'screenshots');

const results = [];

function run(label, cmd, cwd = ROOT) {
  console.log(`\n▶ ${label}`);
  try {
    execSync(cmd, { cwd, stdio: 'inherit', env: { ...process.env, FORCE_COLOR: '1' } });
    results.push({ label, status: 'PASS' });
    console.log(`✅ ${label} — PASS`);
  } catch {
    results.push({ label, status: 'FAIL' });
    console.error(`❌ ${label} — FAIL`);
  }
}

console.log('╔══════════════════════════════════════╗');
console.log('║     JARVIS Self-Test Suite           ║');
console.log('╚══════════════════════════════════════╝');

if (!fs.existsSync(SCREENSHOTS)) {
  fs.mkdirSync(SCREENSHOTS, { recursive: true });
}

run(
  'Python unit tests',
  '../../.venv/bin/python -m pytest tests/ -v',
  path.join(ROOT, 'apps/orchestrator'),
);

run('Playwright E2E + screenshots', 'npx playwright test', ROOT);

console.log('\n══════════════════════════════════════');
console.log('Results:');
results.forEach(({ label, status }) => {
  const icon = status === 'PASS' ? '✅' : '❌';
  console.log(`  ${icon} ${label}`);
});

if (fs.existsSync(SCREENSHOTS)) {
  const shots = fs.readdirSync(SCREENSHOTS).filter((f) => f.endsWith('.png'));
  if (shots.length) {
    console.log(`\n📸 Screenshots captured (${shots.length}):`);
    shots.forEach((s) => console.log(`   screenshots/${s}`));
  }
}

const failed = results.filter((r) => r.status === 'FAIL').length;
console.log(`\n${failed === 0 ? '✅ All tests passed' : `❌ ${failed} test suite(s) failed`}`);
process.exit(failed > 0 ? 1 : 0);
