import { expect, test } from '@playwright/test';
import { CUSTOMER, CUSTOMER_URL, openAs } from './support/identity';

/** Сообщения из validateCheckout (frontends/customer-app/src/lib/checkout.ts). */
const EXPECTED_ERRORS = [
  'Город: от 1 до 128 символов',
  'Улица: от 1 до 256 символов',
  'Индекс: от 3 до 16 символов',
  'Имя получателя: от 1 до 256 символов',
  'Телефон: 7–15 цифр, опционально с «+» в начале',
];

test('checkout: пустая форма показывает ошибки и не делает POST', async ({ page }) => {
  await openAs(page, `${CUSTOMER_URL}/`, CUSTOMER);

  await page.locator('main a[href^="/products/"]', { hasText: 'Widget' }).first().click();
  await page.getByRole('button', { name: 'В корзину' }).click();
  await page.getByRole('link', { name: 'Перейти в корзину' }).click();
  await page.getByRole('link', { name: 'Оформить заказ' }).click();
  await expect(page).toHaveURL(/\/checkout$/);
  await expect(page.getByRole('heading', { name: 'Оформление заказа' })).toBeVisible();

  // Собираем POST-запросы создания заказа; до клика их быть не должно.
  const orderPosts: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().includes('/customer/orders')) {
      orderPosts.push(request.url());
    }
  });

  // Страна по умолчанию RU, остальные поля пустые.
  await page.getByRole('button', { name: 'Оформить заказ' }).click();

  for (const message of EXPECTED_ERRORS) {
    await expect(page.getByText(message, { exact: true })).toBeVisible();
  }

  await expect(page).toHaveURL(/\/checkout$/);

  // Даём возможному (ошибочному) запросу проявиться и проверяем, что его нет.
  await page.waitForTimeout(500);
  await expect
    .poll(() => orderPosts, {
      timeout: 2_000,
      message: 'POST /customer/orders не должен выполняться при ошибках валидации',
    })
    .toHaveLength(0);
});
