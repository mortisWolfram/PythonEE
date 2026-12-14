import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { COURIER_URL, CUSTOMER_URL, E2E_COMPOSE, SELLER_URL } from './support/identity';

const HEALTH_URLS = [
  'http://localhost:8000/health',
  'http://localhost:8001/health',
  'http://localhost:8002/health',
  'http://localhost:8003/health',
];

/** В compose-режиме SPA раздаёт nginx — проверяем и их healthz. */
const SPA_HEALTH_URLS = E2E_COMPOSE
  ? [`${CUSTOMER_URL}/healthz`, `${SELLER_URL}/healthz`, `${COURIER_URL}/healthz`]
  : [];

/** Ищет корень репозитория (каталог с docker-compose.yml), поднимаясь от cwd. */
function resolveRepoRoot(): string {
  let dir = process.cwd();
  for (let depth = 0; depth < 6; depth += 1) {
    if (existsSync(path.join(dir, 'docker-compose.yml'))) {
      return dir;
    }
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return process.cwd();
}

async function assertStandIsUp(): Promise<void> {
  for (const url of [...HEALTH_URLS, ...SPA_HEALTH_URLS]) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(5_000) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
    } catch (error) {
      throw new Error(
        `Стенд не поднят: ${url} недоступен (${(error as Error).message}). ` +
          'Выполните `docker compose up -d --wait` и повторите запуск.',
      );
    }
  }
}

function seedDemoData(): void {
  const repoRoot = resolveRepoRoot();
  const args = [
    'compose',
    'exec',
    '-T',
    'core',
    'uv',
    'run',
    '--no-sync',
    'python',
    '/app/scripts/seed_demo.py',
  ];

  try {
    const output = execFileSync('docker', args, {
      cwd: repoRoot,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
      timeout: 60_000,
    });
    console.log(output.trim());
  } catch (error) {
    const failure = error as { stdout?: string | Buffer; stderr?: string | Buffer };
    const stdout = failure.stdout ? String(failure.stdout).trim() : '';
    const stderr = failure.stderr ? String(failure.stderr).trim() : '';
    throw new Error(
      'Не удалось засеять демо-данные в контейнере core ' +
        '(docker compose exec -T core uv run --no-sync python /app/scripts/seed_demo.py).\n' +
        `stdout:\n${stdout}\n` +
        `stderr:\n${stderr}\n` +
        'Альтернатива: выполните `uv run python scripts/seed_demo.py` из корня репозитория ' +
        'или задайте E2E_SKIP_SEED=1, если данные уже засеяны.',
    );
  }
}

export default async function globalSetup(): Promise<void> {
  await assertStandIsUp();

  if (process.env.E2E_SKIP_SEED === '1') {
    return;
  }

  seedDemoData();
}
