import { describe, expect, it } from 'vitest';
import {
  COURIER_STATUS_FILTERS,
  canMarkDelivered,
  formatAddress,
  isDeliverySettled,
  nextPollIntervalMs,
  parsePage,
  parseStatusFilter,
  type Address,
  type Delivery,
  type DeliveryStatus,
} from './delivery';

function makeDelivery(overrides: Partial<Delivery> = {}): Delivery {
  return {
    deliveryId: 'dddddddd-dddd-4ddd-8ddd-dddddddddd01',
    orderId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01',
    courierId: '33333333-3333-4333-8333-333333333333',
    status: 'assigned',
    address: {
      country: 'RU',
      city: 'Москва',
      street: 'Тверская',
      building: '1',
      postalCode: '101000',
    },
    recipient: { name: 'Иван Петров', phone: '+79991234567' },
    orderSummary: {
      itemsCount: 1,
      items: [{ productId: 'p1', name: 'Widget', quantity: 1 }],
    },
    assignedAt: '2026-01-01T00:00:00.000Z',
    deliveredAt: null,
    version: 1,
    ...overrides,
  };
}

const ALL_STATUSES: DeliveryStatus[] = [
  'pending_assignment',
  'assigned',
  'picked_up',
  'delivered',
  'failed',
];

describe('canMarkDelivered', () => {
  it('allows assigned and picked_up deliveries', () => {
    expect(canMarkDelivered(makeDelivery({ status: 'assigned' }))).toBe(true);
    expect(canMarkDelivered(makeDelivery({ status: 'picked_up' }))).toBe(true);
  });

  it('rejects pending_assignment, delivered and failed deliveries', () => {
    expect(canMarkDelivered(makeDelivery({ status: 'pending_assignment' }))).toBe(false);
    expect(canMarkDelivered(makeDelivery({ status: 'delivered' }))).toBe(false);
    expect(canMarkDelivered(makeDelivery({ status: 'failed' }))).toBe(false);
  });
});

describe('isDeliverySettled', () => {
  it('is true only for delivered', () => {
    expect(isDeliverySettled(makeDelivery({ status: 'delivered' }))).toBe(true);
  });

  it('is false for every other status', () => {
    for (const status of ALL_STATUSES.filter((value) => value !== 'delivered')) {
      expect(isDeliverySettled(makeDelivery({ status }))).toBe(false);
    }
  });
});

describe('parseStatusFilter', () => {
  it('accepts every supported status', () => {
    for (const status of ALL_STATUSES) {
      expect(parseStatusFilter(status)).toBe(status);
    }
  });

  it('returns null for empty, garbage and non-normalized values', () => {
    expect(parseStatusFilter(null)).toBeNull();
    expect(parseStatusFilter('')).toBeNull();
    expect(parseStatusFilter('garbage')).toBeNull();
    expect(parseStatusFilter('ASSIGNED')).toBeNull();
    expect(parseStatusFilter(' assigned')).toBeNull();
    expect(parseStatusFilter('assigned ')).toBeNull();
  });
});

describe('parsePage', () => {
  it('defaults to the first page for missing or empty values', () => {
    expect(parsePage(null)).toBe(1);
    expect(parsePage('')).toBe(1);
  });

  it('accepts a positive safe integer page', () => {
    expect(parsePage('500')).toBe(500);
    expect(parsePage('2')).toBe(2);
  });

  it('falls back to the first page for invalid, fractional and unsafe values', () => {
    for (const raw of ['0', '-1', '1.9', 'abc', '1e999', '1e21', '9007199254740992']) {
      expect(parsePage(raw)).toBe(1);
    }
  });
});

describe('nextPollIntervalMs', () => {
  it('does not poll until 202 is accepted', () => {
    expect(
      nextPollIntervalMs({
        accepted: false,
        pollTimedOut: false,
        hasError: false,
        delivery: makeDelivery({ status: 'assigned' }),
      }),
    ).toBe(false);
  });

  it('polls every 2000 ms by default while the delivery is not delivered', () => {
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: false,
        hasError: false,
        delivery: makeDelivery({ status: 'assigned' }),
      }),
    ).toBe(2000);
  });

  it('keeps polling while delivery data has not arrived yet', () => {
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: false,
        hasError: false,
        delivery: undefined,
      }),
    ).toBe(2000);
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: false,
        hasError: false,
        delivery: null,
      }),
    ).toBe(2000);
  });

  it('stops once the delivery is delivered', () => {
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: false,
        hasError: false,
        delivery: makeDelivery({ status: 'delivered' }),
      }),
    ).toBe(false);
  });

  it('stops on a polling error', () => {
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: false,
        hasError: true,
        delivery: makeDelivery({ status: 'assigned' }),
      }),
    ).toBe(false);
  });

  it('stops after the timeout even if the delivery is not delivered', () => {
    expect(
      nextPollIntervalMs({
        accepted: true,
        pollTimedOut: true,
        hasError: false,
        delivery: makeDelivery({ status: 'assigned' }),
      }),
    ).toBe(false);
  });

  it('returns a custom interval unchanged', () => {
    expect(
      nextPollIntervalMs(
        {
          accepted: true,
          pollTimedOut: false,
          hasError: false,
          delivery: makeDelivery({ status: 'picked_up' }),
        },
        500,
      ),
    ).toBe(500);
  });

  it('passes a zero interval through instead of falling back to the default', () => {
    expect(
      nextPollIntervalMs(
        {
          accepted: true,
          pollTimedOut: false,
          hasError: false,
          delivery: makeDelivery({ status: 'assigned' }),
        },
        0,
      ),
    ).toBe(0);
  });
});

describe('formatAddress', () => {
  it('joins country, postal code, city, street and building', () => {
    expect(formatAddress(makeDelivery().address)).toBe('RU, 101000, Москва, Тверская, 1');
  });

  it('appends the apartment to the building with a dash', () => {
    const address: Address = { ...makeDelivery().address, building: '12', apartment: '42' };

    expect(formatAddress(address)).toBe('RU, 101000, Москва, Тверская, 12-42');
  });

  it('does not add a tail when the apartment is empty or whitespace', () => {
    for (const apartment of ['', '   ']) {
      const address: Address = { ...makeDelivery().address, apartment };

      const formatted = formatAddress(address);

      expect(formatted).toBe('RU, 101000, Москва, Тверская, 1');
      expect(formatted).not.toContain(', ,');
      expect(formatted.endsWith(',')).toBe(false);
      expect(formatted).not.toContain('1-');
    }
  });

  it('drops an empty street instead of leaving an empty segment', () => {
    const address: Address = { ...makeDelivery().address, street: '' };

    const formatted = formatAddress(address);

    expect(formatted).toBe('RU, 101000, Москва, 1');
    expect(formatted).not.toContain(', ,');
  });

  it('drops whitespace-only parts and an apartment without a building', () => {
    const address: Address = {
      country: 'RU',
      postalCode: '101000',
      city: '   ',
      street: '\t',
      building: '  ',
      apartment: '42',
    };

    expect(formatAddress(address)).toBe('RU, 101000');
  });

  it('trims the apartment before appending it to the building', () => {
    const address: Address = { ...makeDelivery().address, apartment: ' 42 ' };

    expect(formatAddress(address)).toBe('RU, 101000, Москва, Тверская, 1-42');
  });
});

describe('COURIER_STATUS_FILTERS', () => {
  it('mirrors the contract DeliveryStatus enum exactly, in order and without duplicates', () => {
    // Тестовый ALL_STATUSES — копия контрактного enum; производственная
    // константа должна ей ровно соответствовать (дубль сломал бы React-ключи
    // в фильтре DeliveriesPage, пропуск — скрыл бы кнопку).
    expect(COURIER_STATUS_FILTERS).toEqual(ALL_STATUSES);
    expect(new Set(COURIER_STATUS_FILTERS).size).toBe(COURIER_STATUS_FILTERS.length);
  });
});

describe('formatAddress robustness', () => {
  const base: Address = {
    country: 'RU',
    city: 'Москва',
    street: 'Тверская',
    building: '1',
    postalCode: '101000',
  };

  it('does not throw when city/street/building are empty', () => {
    // Контракт запрещает пустые строки (minLength: 1), а courier-BFF ответил
    // бы 502 на такой ответ core, поэтому до фронта такие данные не доходят.
    // Форматтер обязан оставаться тотальным: падение здесь сломало бы карточку.
    const address: Address = { ...base, city: '', street: '', building: '' };

    expect(() => formatAddress(address)).not.toThrow();
  });

  it('keeps the separator invariants for whitespace-only parts (контракт их разрешает)', () => {
    // '   ' проходит minLength: 1, поэтому такой адрес валиден по контракту.
    const address: Address = {
      ...base,
      city: '   ',
      street: '   ',
      building: '   ',
      apartment: '42',
    };

    const formatted = formatAddress(address);

    expect(formatted.endsWith(',')).toBe(false);
    expect(formatted).not.toContain(', ,');
  });
});
