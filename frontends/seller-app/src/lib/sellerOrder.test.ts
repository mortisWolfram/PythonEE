import { describe, expect, it } from 'vitest';
import {
  canShip,
  isShipSettled,
  parseStatusFilter,
  sellerTotalKopecks,
  type SellerOrder,
} from './sellerOrder';

function makeOrder(overrides: Partial<SellerOrder> = {}): SellerOrder {
  return {
    orderId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa10',
    status: 'new',
    items: [
      {
        productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01',
        name: 'Widget',
        quantity: 1,
        unitPrice: { amount: '100.00', currency: 'RUB' },
        shipped: false,
      },
    ],
    createdAt: '2026-01-01T00:00:00.000Z',
    version: 1,
    ...overrides,
  };
}

describe('canShip', () => {
  it('allows shipping a new order with an unshipped item', () => {
    expect(canShip(makeOrder({ status: 'new' }))).toBe(true);
  });

  it('rejects a new order when every item is already shipped', () => {
    expect(
      canShip(
        makeOrder({
          status: 'new',
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: true,
            },
          ],
        }),
      ),
    ).toBe(false);
  });

  it('allows shipping a partially shipped order with an unshipped item', () => {
    expect(
      canShip(
        makeOrder({
          status: 'partially_shipped',
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: true,
            },
            {
              productId: 'p2',
              name: 'Gadget',
              quantity: 1,
              unitPrice: { amount: '50.00', currency: 'RUB' },
              shipped: false,
            },
          ],
        }),
      ),
    ).toBe(true);
  });

  it('rejects a partially shipped order when all items are shipped', () => {
    expect(
      canShip(
        makeOrder({
          status: 'partially_shipped',
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: true,
            },
          ],
        }),
      ),
    ).toBe(false);
  });

  it('rejects shipped and delivered orders', () => {
    expect(canShip(makeOrder({ status: 'shipped' }))).toBe(false);
    expect(canShip(makeOrder({ status: 'delivered' }))).toBe(false);
  });

  it('rejects an order with no items', () => {
    expect(canShip(makeOrder({ items: [] }))).toBe(false);
  });
});

describe('sellerTotalKopecks', () => {
  it('returns 0 for an empty item list', () => {
    expect(sellerTotalKopecks(makeOrder({ items: [] }))).toBe(0);
  });

  it('sums line totals in integer kopecks without float drift', () => {
    const total = sellerTotalKopecks(
      makeOrder({
        items: [
          {
            productId: 'p1',
            name: 'Widget',
            quantity: 2,
            unitPrice: { amount: '100.00', currency: 'RUB' },
            shipped: false,
          },
          {
            productId: 'p2',
            name: 'Gadget',
            quantity: 1,
            unitPrice: { amount: '49.99', currency: 'RUB' },
            shipped: false,
          },
        ],
      }),
    );

    expect(total).toBe(24999);
  });
});

describe('isShipSettled', () => {
  it('is false for an empty item list', () => {
    expect(isShipSettled(makeOrder({ items: [] }))).toBe(false);
  });

  it('is false while at least one item is not shipped', () => {
    expect(
      isShipSettled(
        makeOrder({
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: true,
            },
            {
              productId: 'p2',
              name: 'Gadget',
              quantity: 1,
              unitPrice: { amount: '50.00', currency: 'RUB' },
              shipped: false,
            },
          ],
        }),
      ),
    ).toBe(false);
  });

  it('is true when every item is shipped', () => {
    expect(
      isShipSettled(
        makeOrder({
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: true,
            },
            {
              productId: 'p2',
              name: 'Gadget',
              quantity: 1,
              unitPrice: { amount: '50.00', currency: 'RUB' },
              shipped: true,
            },
          ],
        }),
      ),
    ).toBe(true);
  });
});

describe('parseStatusFilter', () => {
  it('returns null for null, empty or garbage values', () => {
    expect(parseStatusFilter(null)).toBeNull();
    expect(parseStatusFilter('')).toBeNull();
    expect(parseStatusFilter('garbage')).toBeNull();
  });

  it('accepts every supported status', () => {
    expect(parseStatusFilter('new')).toBe('new');
    expect(parseStatusFilter('partially_shipped')).toBe('partially_shipped');
    expect(parseStatusFilter('shipped')).toBe('shipped');
    expect(parseStatusFilter('delivered')).toBe('delivered');
  });
});
