import { expect, test } from '@playwright/test';
import {
  COURIER,
  COURIER_URL,
  CUSTOMER,
  CUSTOMER_URL,
  SELLER,
  SELLER_URL,
  openAs,
  uniqueStreet,
} from './support/identity';
import {
  assertNoReload,
  markNoReload,
  readSseState,
  reloadUntil,
  waitForOrderPage,
} from './support/flow';

test.describe.configure({ mode: 'serial' });

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

test('customer → seller → courier → customer SSE', async ({ browser }) => {
  const context = await browser.newContext();
  const customer = await context.newPage();
  const seller = await context.newPage();
  const courier = await context.newPage();

  try {
    // ---------- 1. Customer: каталог → товар → корзина → checkout ----------
    await openAs(customer, `${CUSTOMER_URL}/`, CUSTOMER);

    // Карточка каталога — <a href="/products/..."> с блочным содержимым:
    // Chromium не вычисляет accessible name для такого link, поэтому ищем по href+тексту.
    const productCard = customer
      .locator('main a[href^="/products/"]', { hasText: 'Widget' })
      .first();
    await expect(productCard).toBeVisible();
    await productCard.click();

    await expect(customer.getByRole('heading', { name: 'Widget' })).toBeVisible();
    await customer.getByRole('button', { name: 'В корзину' }).click();
    await customer.getByRole('link', { name: 'Перейти в корзину' }).click();

    await expect(customer).toHaveURL(/\/cart$/);
    await customer.getByRole('link', { name: 'Оформить заказ' }).click();
    await expect(customer.getByRole('heading', { name: 'Оформление заказа' })).toBeVisible();

    const street = uniqueStreet();
    const comment = `E2E ${street}`;

    await customer.getByLabel('Страна').fill('RU');
    await customer.getByLabel('Индекс').fill('101000');
    await customer.getByLabel('Город').fill('Moscow');
    await customer.getByLabel('Улица').fill(street);
    await customer.getByLabel('Дом').fill('7');
    await customer.getByLabel('Квартира').fill('12');
    await customer.getByLabel('Имя получателя').fill('E2E User');
    await customer.getByLabel('Телефон получателя').fill('+79990000000');
    await customer.getByLabel('Комментарий').fill(comment);

    await customer.getByRole('button', { name: 'Оформить заказ' }).click();

    // ---------- 2. Customer: заказ создан (202 → /orders/:id) ----------
    await expect(customer).toHaveURL(/\/orders\/[0-9a-f-]{36}$/, { timeout: 30_000 });
    const orderId = new URL(customer.url()).pathname.split('/').pop() ?? '';
    expect(orderId, 'заказ должен получить UUID').toMatch(UUID_RE);

    const shortOrderId = orderId.slice(0, 8);

    await waitForOrderPage(customer, orderId);

    // SSE открывается сразу, но статусы прилетают позже — версия нужна как база.
    await expect
      .poll(async () => (await readSseState(customer)).state, {
        timeout: 20_000,
        message: 'SSE-соединение customer не перешло в состояние open',
      })
      .toBe('open');

    const versionBefore = Number((await readSseState(customer)).version);
    expect(Number.isFinite(versionBefore), 'version в блоке SSE должен быть числом').toBe(true);

    const noReloadMarker = await markNoReload(customer);

    // ---------- 3. Seller: /?status=new → заказ → «Отгрузить» ----------
    const sellerListUrl = `${SELLER_URL}/?status=new`;
    await openAs(seller, sellerListUrl, SELLER);
    const sellerCard = seller.locator('main ul a', { hasText: `#${shortOrderId}` });
    await reloadUntil(seller, sellerListUrl, sellerCard);

    await sellerCard.click();
    await expect(seller).toHaveURL(new RegExp(`/orders/${orderId}$`));
    await expect(seller.locator('h1')).toContainText(`#${shortOrderId}`);

    const shipButton = seller.getByRole('button', { name: 'Отгрузить' });
    await expect(shipButton).toBeVisible();

    // Продавец не должен перезагружаться: статус обязан прийти polling'ом.
    const sellerNoReloadMarker = await markNoReload(seller);
    await shipButton.click();

    await expect(seller.getByRole('status')).toContainText('Отгрузка принята');
    await expect(seller.locator('[data-status="shipped"]')).toBeVisible({ timeout: 30_000 });
    await expect(seller.locator('dl').first()).toContainText('Отгружен:');
    await expect(shipButton).toHaveCount(0);
    await assertNoReload(seller, sellerNoReloadMarker, 'seller');

    // ---------- 4. Courier: доставка → «Доставлено» ----------
    await openAs(courier, `${COURIER_URL}/`, COURIER);
    const deliveryCard = courier.locator('main ul a', { hasText: `#${shortOrderId}` });
    await reloadUntil(courier, `${COURIER_URL}/`, deliveryCard, 45_000);

    await deliveryCard.click();
    await expect(courier.getByRole('heading', { name: /Доставка\s*#/ })).toBeVisible();

    const deliveredButton = courier.getByRole('button', { name: 'Доставлено' });
    try {
      await expect(deliveredButton).toBeVisible({ timeout: 20_000 });
    } catch (error) {
      const bodyText = (await courier.locator('body').innerText())
        .replace(/\s+/g, ' ')
        .slice(0, 500);
      throw new Error(
        `${(error as Error).message}\n` +
          `Кнопка «Доставлено» недоступна — доставка не в статусе assigned/picked_up. ` +
          `Текст страницы: ${bodyText}`,
      );
    }

    await deliveredButton.click();
    await expect(courier.getByRole('status')).toContainText('Доставка принята');
    await expect(courier.locator('[data-status="delivered"]')).toBeVisible({ timeout: 30_000 });
    await expect(courier.locator('dl').first()).toContainText('Доставлена:');
    await expect(deliveredButton).toHaveCount(0);

    // ---------- 5. Customer: SSE принёс delivered без перезагрузки ----------
    await expect(customer.locator('[data-status="delivered"]')).toBeVisible({ timeout: 30_000 });
    await expect(customer.locator('main article header').first()).toContainText('Доставлен:');

    await expect
      .poll(async () => Number((await readSseState(customer)).version), {
        timeout: 30_000,
        message: 'версия заказа в customer не выросла после доставки',
      })
      .toBeGreaterThan(versionBefore);

    const sse = await readSseState(customer);
    expect(sse.state).toBe('open');
    expect(sse.lastEventId).not.toBe('—');

    await assertNoReload(customer, noReloadMarker, 'customer');
  } finally {
    await context.close();
  }
});
