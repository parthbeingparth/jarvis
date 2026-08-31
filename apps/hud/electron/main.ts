import { app, BrowserWindow, protocol } from 'electron';
import { spawn, ChildProcess } from 'child_process';
import path from 'path';
import fs from 'fs';
import http from 'http';
import { log, logError, logPath, installGlobalHandlers } from './logger';

const ORCHESTRATOR_PORT = 8765;
const isDev = !app.isPackaged && !process.env.JARVIS_PROD;
let orchestratorProcess: ChildProcess | null = null;
let mainWindow: BrowserWindow | null = null;

installGlobalHandlers();

// Chromium otherwise mutes the launch greeting when the browser
// SpeechSynthesis fallback is used without a preceding user gesture
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

protocol.registerSchemesAsPrivileged([
  {
    scheme: 'jarvis',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);

const MIME_TYPES: Record<string, string> = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.css': 'text/css',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
};

function getDistPath(): string {
  return path.join(__dirname, '..', 'dist');
}

function registerJarvisProtocol(): void {
  const distPath = getDistPath();
  log('protocol', `serving dist from ${distPath}`, {
    exists: fs.existsSync(distPath),
    entries: fs.existsSync(distPath) ? fs.readdirSync(distPath) : [],
  });

  protocol.handle('jarvis', async (request) => {
    let relative: string;
    try {
      relative = decodeURIComponent(new URL(request.url).pathname);
    } catch (err) {
      logError('protocol', `bad url ${request.url}`, err);
      return new Response('Bad request', { status: 400 });
    }

    if (relative.startsWith('/')) relative = relative.slice(1);
    if (!relative || relative.endsWith('/')) relative += 'index.html';

    const filePath = path.join(distPath, relative);
    if (!filePath.startsWith(distPath)) {
      log('protocol', `blocked traversal ${relative}`);
      return new Response('Forbidden', { status: 403 });
    }

    try {
      const body = fs.readFileSync(filePath);
      const mime = MIME_TYPES[path.extname(filePath).toLowerCase()] ?? 'application/octet-stream';
      log('protocol', `200 ${relative}`, { bytes: body.length, mime });
      return new Response(body, { status: 200, headers: { 'content-type': mime } });
    } catch (err) {
      logError('protocol', `404 ${relative} (${filePath})`, err);
      return new Response('Not found', { status: 404 });
    }
  });
}

function getOrchestratorScript(): string {
  const homeScript = path.join(app.getPath('home'), '.jarvis', 'run-orchestrator.sh');
  if (fs.existsSync(homeScript)) return homeScript;

  const devScript = path.join(__dirname, '../../../scripts/run-orchestrator-dev.sh');
  if (fs.existsSync(devScript)) return devScript;

  return homeScript;
}

async function pingOrchestrator(): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${ORCHESTRATOR_PORT}/api/health`, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(2000, () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function waitForOrchestrator(maxWaitMs: number): Promise<boolean> {
  const start = Date.now();
  let attempts = 0;
  while (Date.now() - start < maxWaitMs) {
    attempts += 1;
    if (await pingOrchestrator()) {
      log('orchestrator', `healthy after ${attempts} attempt(s), ${Date.now() - start}ms`);
      return true;
    }
    // 250ms poll (was 500ms): halves the average time between "uvicorn ready"
    // and "HUD sees it", which used to cost ~250ms on a warm boot.
    await new Promise((r) => setTimeout(r, 250));
  }
  log('orchestrator', `not healthy after ${attempts} attempt(s)`);
  return false;
}

function ensureStableVoiceHelper(): string {
  const stable = path.join(app.getPath('home'), '.jarvis', 'bin', 'JarvisListen.app');
  if (!fs.existsSync(stable) && app.isPackaged) {
    const bundled = path.join(process.resourcesPath, 'voice', 'JarvisListen.app');
    if (fs.existsSync(bundled)) {
      fs.mkdirSync(path.dirname(stable), { recursive: true });
      fs.cpSync(bundled, stable, { recursive: true });
      log('voice', `seeded one-time helper at ${stable}`);
    }
  }
  return stable;
}

async function startOrchestrator(): Promise<void> {
  if (await pingOrchestrator()) {
    log('orchestrator', 'already running, reusing existing process');
    return;
  }

  const script = getOrchestratorScript();
  if (!fs.existsSync(script)) {
    log('orchestrator', `script missing at ${script} — run: npm run bootstrap`);
    return;
  }

  log('orchestrator', `spawning ${script}`);
  const logDir = path.join(app.getPath('home'), '.jarvis', 'logs');
  fs.mkdirSync(logDir, { recursive: true });
  const logFd = fs.openSync(path.join(logDir, 'orchestrator.log'), 'a');
  const stableVoice = ensureStableVoiceHelper();
  // Do not point JARVIS_VOICE_APP at the bundled copy — ad-hoc resign on every
  // package rotates TCC. Python always prefers ~/.jarvis/bin when present.
  log('voice', `stable helper ${stableVoice}${fs.existsSync(stableVoice) ? '' : ' (missing)'}`);
  const env = {
    ...process.env,
  };
  orchestratorProcess = spawn('bash', [script], {
    stdio: ['ignore', logFd, logFd],
    env,
  });

  orchestratorProcess.on('error', (err) => logError('orchestrator', 'spawn failed', err));
  orchestratorProcess.on('exit', (code, signal) =>
    log('orchestrator', `exited code=${code} signal=${signal}`),
  );
}

function stopOrchestrator(): void {
  if (orchestratorProcess && !orchestratorProcess.killed) {
    log('orchestrator', 'stopping');
    orchestratorProcess.kill('SIGTERM');
    orchestratorProcess = null;
  }
}

/**
 * Probes the live DOM so a blank window can be distinguished from a failed
 * asset load without needing screen-recording permission.
 */
async function reportRenderState(wc: Electron.WebContents, delayMs = 2500): Promise<void> {
  await new Promise((r) => setTimeout(r, delayMs));
  try {
    const state = await wc.executeJavaScript(`(() => {
      const root = document.getElementById('root');
      const painted = Array.from(document.querySelectorAll('body *')).filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      }).length;
      return {
        title: document.title,
        rootChildren: root ? root.childElementCount : -1,
        bodyChars: document.body.innerHTML.length,
        visibleElements: painted,
        stylesheets: document.styleSheets.length,
        testIds: Array.from(document.querySelectorAll('[data-testid]')).map((el) => el.getAttribute('data-testid')),
      };
    })()`);
    log('render-check', 'DOM state', state);
    if (!state || state.rootChildren <= 0) {
      log('render-check', 'BLANK: #root has no children');
    }
  } catch (err) {
    logError('render-check', 'probe failed', err);
  }
}

async function captureWindow(destPath: string): Promise<void> {
  if (!mainWindow) return;
  try {
    const image = await mainWindow.webContents.capturePage();
    fs.mkdirSync(path.dirname(destPath), { recursive: true });
    fs.writeFileSync(destPath, image.toPNG());
    log('capture', `wrote ${destPath}`);
  } catch (err) {
    logError('capture', `failed writing ${destPath}`, err);
  }
}

/** Captures the boot timeline so a stalled phase is visible in the artifacts. */
async function captureTimeline(destPath: string): Promise<void> {
  const dir = path.dirname(destPath);
  const base = path.basename(destPath, '.png');
  const marks = [3000, 8000, 14000, 22000];
  let elapsed = 0;
  for (const mark of marks) {
    await new Promise((r) => setTimeout(r, mark - elapsed));
    elapsed = mark;
    await captureWindow(path.join(dir, `${base}-${mark / 1000}s.png`));
    if (mainWindow) await reportRenderState(mainWindow.webContents, 0);
  }
}

function createWindow(): void {
  log('window', 'creating BrowserWindow', { isDev, packaged: app.isPackaged });

  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    backgroundColor: '#0a0e17',
    titleBarStyle: 'hiddenInset',
    title: 'JARVIS',
    // Native macOS fullscreen (green-button behavior): dedicated Space, menu
    // bar hides on hover, cinematic transition. `simpleFullscreen` was tried
    // first but that mode floats the window over the desktop instead of
    // taking over the display, which felt like a normal app not a HUD.
    fullscreen: true,
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
    },
  });

  const wc = mainWindow.webContents;

  wc.on('did-start-loading', () => log('window', 'did-start-loading'));
  wc.on('dom-ready', () => log('window', 'dom-ready'));
  wc.on('did-finish-load', () => {
    log('window', 'did-finish-load');
    void reportRenderState(wc);
    if (process.env.JARVIS_SCREENSHOT) void captureTimeline(process.env.JARVIS_SCREENSHOT);
  });
  wc.on('did-fail-load', (_e, code, desc, url) =>
    log('window', `did-fail-load code=${code} desc=${desc} url=${url}`),
  );
  wc.on('render-process-gone', (_e, details) => log('window', 'render-process-gone', details));
  wc.on('preload-error', (_e, preloadPath, err) => logError('window', `preload ${preloadPath}`, err));
  wc.on('console-message', (_e, level, message, line, sourceId) =>
    log('renderer', `[level=${level}] ${message} (${sourceId}:${line})`),
  );

  const target = isDev ? 'http://localhost:5174' : 'jarvis://app/index.html';
  log('window', `loading ${target}`);
  mainWindow.loadURL(target).catch((err) => logError('window', `loadURL ${target}`, err));

  if (isDev || process.env.JARVIS_DEVTOOLS) {
    wc.openDevTools({ mode: 'detach' });
  }

  mainWindow.on('closed', () => {
    log('window', 'closed');
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  log('app', `ready — electron=${process.versions.electron} node=${process.versions.node}`);
  log('app', `log file: ${logPath()}`);
  log('app', `__dirname=${__dirname}`);

  if (!isDev) registerJarvisProtocol();

  // Parallelize: startOrchestrator only spawns a bash script — no reason to
  // await it. The window can paint while Python is still booting.
  createWindow();
  void startOrchestrator();
  void waitForOrchestrator(30000);

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    stopOrchestrator();
    app.quit();
  }
});

app.on('before-quit', () => {
  log('app', 'before-quit');
  stopOrchestrator();
});
