import fs from 'fs';
import os from 'os';
import path from 'path';

const LOG_DIR = path.join(os.homedir(), '.jarvis', 'logs');
const LOG_FILE = path.join(LOG_DIR, 'hud.log');

let stream: fs.WriteStream | null = null;

function ensureStream(): fs.WriteStream | null {
  if (stream) return stream;
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    stream = fs.createWriteStream(LOG_FILE, { flags: 'a' });
    return stream;
  } catch {
    return null;
  }
}

export function logPath(): string {
  return LOG_FILE;
}

export function log(scope: string, message: string, extra?: unknown): void {
  const time = new Date().toISOString();
  let line = `[${time}] [${scope}] ${message}`;
  if (extra !== undefined) {
    try {
      line += ` ${typeof extra === 'string' ? extra : JSON.stringify(extra)}`;
    } catch {
      line += ' [unserializable]';
    }
  }
  process.stdout.write(line + '\n');
  ensureStream()?.write(line + '\n');
}

export function logError(scope: string, message: string, err?: unknown): void {
  const detail = err instanceof Error ? `${err.message}\n${err.stack ?? ''}` : String(err ?? '');
  log(scope, `ERROR ${message} ${detail}`.trim());
}

export function installGlobalHandlers(): void {
  process.on('uncaughtException', (err) => logError('process', 'uncaughtException', err));
  process.on('unhandledRejection', (err) => logError('process', 'unhandledRejection', err));
}
