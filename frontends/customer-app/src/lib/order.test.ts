import { describe, expect, it } from 'vitest';
import type { components } from '@python-ee/frontend-kit';
import { newerOrder, selectOrder } from './order';

type Order = components['schemas']['Order'];

function makeOrder(version: number): Order {
  return {
    orderId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa10',
    customerId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa20',
    status: 'new',
    items: [
      {
        productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01',
        sellerId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa30',
        name: 'Widget',
        quantity: 1,
        unitPrice: { amount: '100.00', currency: 'RUB' },
        shipped: false,
      },
    ],
    totalAmount: { amount: '100.00', currency: 'RUB' },
    deliveryAddress: {
      country: 'RU',
      city: 'Москва',
      street: 'ул. Ленина',
      building: '10',
      apartment: '42',
      postalCode: '101000',
    },
    recipient: { name: 'Иван Иванов', phone: '+79991234567' },
    createdAt: '2026-01-01T00:00:00.000Z',
    version,
  };
}

describe('newerOrder', () => {
  it('returns null when both sides are null', () => {
    expect(newerOrder(null, null)).toBeNull();
  });

  it('returns the non-null side when the other side is null', () => {
    const a = makeOrder(2);
    const b = makeOrder(3);

    expect(newerOrder(null, b)).toBe(b);
    expect(newerOrder(a, null)).toBe(a);
  });

  it('returns the order with the higher version', () => {
    const aOld = makeOrder(2);
    const bNew = makeOrder(3);
    const aNew = makeOrder(3);
    const bOld = makeOrder(2);

    expect(newerOrder(aOld, bNew)).toBe(bNew);
    expect(newerOrder(aNew, bOld)).toBe(aNew);
  });

  it('returns the first argument when versions are equal', () => {
    const a = makeOrder(5);
    const b = makeOrder(5);

    expect(newerOrder(a, b)).toBe(a);
  });
});

describe('selectOrder', () => {
  it('returns null when both sides are null', () => {
    expect(selectOrder(null, null)).toBeNull();
  });

  it('returns the non-null side when the other side is null', () => {
    const local = makeOrder(2);
    const snapshot = makeOrder(3);

    expect(selectOrder(local, null)).toBe(local);
    expect(selectOrder(null, snapshot)).toBe(snapshot);
  });

  it('prefers the snapshot when versions are equal', () => {
    const local = makeOrder(4);
    const snapshot = makeOrder(4);

    expect(selectOrder(local, snapshot)).toBe(snapshot);
  });

  it('returns the newer side', () => {
    const localOld = makeOrder(2);
    const snapshotNew = makeOrder(3);
    const localNew = makeOrder(5);
    const snapshotOld = makeOrder(4);

    expect(selectOrder(localOld, snapshotNew)).toBe(snapshotNew);
    expect(selectOrder(localNew, snapshotOld)).toBe(localNew);
  });
});
