import { parseAmount, type components } from '@python-ee/frontend-kit';

export type SellerOrder = components['schemas']['SellerOrder'];
export type OrderStatus = components['schemas']['OrderStatus'];

/** Статусы, доступные в фильтре списка заказов продавца. */
export const SELLER_STATUS_FILTERS: readonly OrderStatus[] = [
  'new',
  'partially_shipped',
  'shipped',
  'delivered',
];

/** Отгрузка доступна только для активных заказов, где есть неотгруженная позиция. */
export function canShip(order: SellerOrder): boolean {
  const isActive = order.status === 'new' || order.status === 'partially_shipped';
  return isActive && order.items.some((item) => !item.shipped);
}

/** Сумма по позициям продавца в целых копейках (без float-арифметики). */
export function sellerTotalKopecks(order: SellerOrder): number {
  return order.items.reduce(
    (total, item) => total + parseAmount(item.unitPrice.amount) * item.quantity,
    0,
  );
}

/**
 * Статус заказа уже отражает отгрузку (не `new`), и все позиции продавца
 * помечены shipped. Комбинация `status=new` + все items shipped — это лаг
 * read-модели; polling обязан продолжаться, иначе бейдж останется «Новый».
 */
export function isShipSettled(order: SellerOrder): boolean {
  return (
    order.status !== 'new' &&
    order.items.length > 0 &&
    order.items.every((item) => item.shipped)
  );
}

export interface PollDecisionInput {
  shipAccepted: boolean;
  pollTimedOut: boolean;
  hasError: boolean;
  order: SellerOrder | null | undefined;
}

/**
 * Интервал polling после 202: false — остановиться, иначе миллисекунды.
 *
 * После `202` итоговый статус приходит асинхронно, поэтому polling идёт до
 * отгрузки всех позиций продавца, но останавливается при ошибке и по таймауту.
 */
export function nextPollIntervalMs(
  input: PollDecisionInput,
  intervalMs: number = 2000,
): number | false {
  if (!input.shipAccepted) return false;
  if (input.pollTimedOut) return false;
  if (input.hasError) return false;
  if (input.order && isShipSettled(input.order)) return false;
  return intervalMs;
}

/** Валидирует значение `status` из URL; мусор превращается в `null`. */
export function parseStatusFilter(raw: string | null): OrderStatus | null {
  if (!raw) return null;
  return (SELLER_STATUS_FILTERS as readonly string[]).includes(raw)
    ? (raw as OrderStatus)
    : null;
}
