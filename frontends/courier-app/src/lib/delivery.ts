import type { components } from '@python-ee/frontend-kit';

export type Delivery = components['schemas']['Delivery'];
export type DeliveryStatus = components['schemas']['DeliveryStatus'];
export type Address = components['schemas']['Address'];

/** Статусы, доступные в фильтре списка доставок курьера. */
export const COURIER_STATUS_FILTERS: readonly DeliveryStatus[] = [
  'pending_assignment',
  'assigned',
  'picked_up',
  'delivered',
  'failed',
];

/** Отметить доставку выполненной можно только из активных статусов. */
export function canMarkDelivered(delivery: Delivery): boolean {
  return delivery.status === 'assigned' || delivery.status === 'picked_up';
}

/** Доставка завершена: polling после 202 останавливается. */
export function isDeliverySettled(delivery: Delivery): boolean {
  return delivery.status === 'delivered';
}

/** Валидирует значение `status` из URL; мусор превращается в `null`. */
export function parseStatusFilter(raw: string | null): DeliveryStatus | null {
  if (!raw) return null;
  return (COURIER_STATUS_FILTERS as readonly string[]).includes(raw)
    ? (raw as DeliveryStatus)
    : null;
}

export interface PollDecisionInput {
  /** 202 получен. */
  accepted: boolean;
  pollTimedOut: boolean;
  hasError: boolean;
  delivery: Delivery | null | undefined;
}

/**
 * Интервал polling после 202: false — остановиться, иначе миллисекунды.
 *
 * После `202` статус `delivered` приходит асинхронно, поэтому polling идёт до
 * завершения доставки, но останавливается при ошибке и по таймауту.
 */
export function nextPollIntervalMs(
  input: PollDecisionInput,
  intervalMs: number = 2000,
): number | false {
  if (!input.accepted) return false;
  if (input.pollTimedOut) return false;
  if (input.hasError) return false;
  if (input.delivery && isDeliverySettled(input.delivery)) return false;
  return intervalMs;
}

/** Валидирует значения `page` из URL; мусор, дробные и небезопасные числа дают `1`. */
export function parsePage(raw: string | null): number {
  if (raw === null || raw.trim() === '') return 1;
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value < 1) return 1;
  // Safe integer уже целое; floor сохраняет контракт с прежней реализацией.
  return Math.floor(value);
}

/** Адрес одной строкой: непустые части через запятую, квартира — через `-` после дома. */
export function formatAddress(address: Address): string {
  const parts = [address.country, address.postalCode, address.city, address.street]
    .map((part) => part?.trim() ?? '')
    .filter((part) => part.length > 0);

  const building = address.building?.trim() ?? '';
  if (building) {
    const apartment = address.apartment?.trim() ?? '';
    parts.push(apartment ? `${building}-${apartment}` : building);
  }

  return parts.join(', ');
}
