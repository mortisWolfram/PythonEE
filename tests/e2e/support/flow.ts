import { expect, type Locator, type Page } from '@playwright/test';

/** Заголовок страницы заказа customer/seller: «Заказ #<8 символов id>». */
export function orderHeading(page: Page, orderId: string): Locator {
  return page.locator('h1', { hasText: `#${orderId.slice(0, 8)}` });
}

/**
 * Ждёт страницу заказа. Из-за отставания Kafka первый GET может вернуть 404 —
 * в этом случае нажимаем «Повторить» (ProblemView) и ждём заголовок снова.
 */
export async function waitForOrderPage(page: Page, orderId: string): Promise<void> {
  const heading = orderHeading(page, orderId);
  const retry = page.getByRole('button', { name: 'Повторить' });

  await expect(heading.or(retry)).toBeVisible({ timeout: 20_000 });

  await expect(async () => {
    if (await retry.isVisible()) {
      await retry.click();
    }
    await expect(heading).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
}

export interface SseState {
  state: string;
  version: string;
  lastEventId: string;
}

/**
 * Читает отладочный блок «SSE» со страницы заказа.
 * textContent, а не innerText: блок внутри закрытого <details>.
 */
export async function readSseState(page: Page): Promise<SseState> {
  const details = page
    .locator('details')
    .filter({ has: page.locator('summary', { hasText: 'SSE' }) });
  const values = details.locator('dd');
  return {
    state: ((await values.nth(0).textContent()) ?? '').trim(),
    version: ((await values.nth(1).textContent()) ?? '').trim(),
    lastEventId: ((await values.nth(2).textContent()) ?? '').trim(),
  };
}

/**
 * Перезагружает страницу списка до появления нужной карточки:
 * проекции заказов/доставок в BFF появляются асинхронно после Kafka.
 */
export async function reloadUntil(
  page: Page,
  url: string,
  locator: Locator,
  timeoutMs = 45_000,
): Promise<void> {
  await expect(async () => {
    await page.goto(url);
    await expect(locator).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: timeoutMs });
}

const NO_RELOAD_FLAG = '__e2eNoReload';

/** Ставит маркер в window, чтобы проверить, что вкладка не перезагружалась. */
export async function markNoReload(page: Page): Promise<string> {
  return page.evaluate((flag) => {
    const marker = crypto.randomUUID();
    (window as unknown as Record<string, unknown>)[flag] = marker;
    return marker;
  }, NO_RELOAD_FLAG);
}

/** Проверяет, что маркер, поставленный markNoReload, сохранился (страница жива). */
export async function assertNoReload(
  page: Page,
  marker: string,
  label = 'страница',
): Promise<void> {
  const value = await page.evaluate(
    (flag) => (window as unknown as Record<string, unknown>)[flag],
    NO_RELOAD_FLAG,
  );
  expect(value, `${label} перезагружалась — ожидали живое состояние без reload`).toBe(marker);
}
