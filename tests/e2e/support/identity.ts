import type { Page } from '@playwright/test';

/** E2E_TARGET=compose — тесты идут против nginx из docker compose (порты 3000–3002). */
export const E2E_COMPOSE = process.env.E2E_TARGET === 'compose';

/** URL приложений compose-стенда (переопределяются переменными окружения). */
export const CUSTOMER_URL =
  process.env.E2E_CUSTOMER_URL ??
  (E2E_COMPOSE ? 'http://localhost:3000' : 'http://localhost:5173');
export const SELLER_URL =
  process.env.E2E_SELLER_URL ??
  (E2E_COMPOSE ? 'http://localhost:3001' : 'http://localhost:5174');
export const COURIER_URL =
  process.env.E2E_COURIER_URL ??
  (E2E_COMPOSE ? 'http://localhost:3002' : 'http://localhost:5175');

/** Ключ, который читает DevAuthProvider из @python-ee/frontend-kit. */
export const IDENTITY_STORAGE_KEY = 'python-ee.identity';

export interface E2EIdentity {
  userId: string;
  role: 'customer' | 'seller' | 'courier';
  tenantId: string;
}

/** Демо-идентичности из scripts/seed_demo.py. */
export const CUSTOMER = {
  userId: '22222222-2222-4222-8222-222222222222',
  role: 'customer',
  tenantId: 'tenant-1',
} as const satisfies E2EIdentity;

export const SELLER = {
  userId: '11111111-1111-4111-8111-111111111111',
  role: 'seller',
  tenantId: 'tenant-1',
} as const satisfies E2EIdentity;

export const COURIER = {
  userId: '33333333-3333-4333-8333-333333333333',
  role: 'courier',
  tenantId: 'tenant-1',
} as const satisfies E2EIdentity;

/**
 * Открывает приложение с заранее заданной identity.
 *
 * localStorage изолирован по origin, поэтому каждая вкладка (5173/5174/5175)
 * получает свою роль независимо от остальных.
 */
export async function openAs(
  page: Page,
  url: string,
  identity: E2EIdentity,
): Promise<void> {
  const payload = JSON.stringify(identity);
  await page.addInitScript((value) => {
    window.localStorage.setItem('python-ee.identity', value);
  }, payload);
  await page.goto(url, { waitUntil: 'domcontentloaded' });
}

/** Уникальный латинский идентификатор улицы для адреса доставки. */
export function uniqueStreet(prefix = 'E2E'): string {
  const timestamp = Date.now().toString(36);
  const random = Math.floor(Math.random() * 36 ** 4)
    .toString(36)
    .padStart(4, '0');
  return `${prefix}-${timestamp}-${random}`;
}
