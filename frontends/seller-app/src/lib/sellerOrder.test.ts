import { describe, expect, it } from 'vitest';
import {
  canShip,
  isShipSettled,
  nextPollIntervalMs,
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

  it('allows shipping a new order when at least one of two items is unshipped', () => {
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

  it('lets status win over item flags: delivered order with an unshipped item stays unshippable', () => {
    expect(
      canShip(
        makeOrder({
          status: 'delivered',
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 1,
              unitPrice: { amount: '100.00', currency: 'RUB' },
              shipped: false,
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

  it('keeps a sub-kopeck fraction exact across repeated items', () => {
    const item = {
      productId: 'p1',
      name: 'Widget',
      quantity: 1,
      unitPrice: { amount: '0.10', currency: 'RUB' },
      shipped: false,
    };

    expect(sellerTotalKopecks(makeOrder({ items: [item, item, item] }))).toBe(30);
  });

  it('multiplies a half-ruble price by quantity without float drift', () => {
    expect(
      sellerTotalKopecks(
        makeOrder({
          items: [
            {
              productId: 'p1',
              name: 'Widget',
              quantity: 2,
              unitPrice: { amount: '250.50', currency: 'RUB' },
              shipped: false,
            },
          ],
        }),
      ),
    ).toBe(50100);
  });

  it('counts shipped and unshipped items equally', () => {
    const price = { amount: '10.00', currency: 'RUB' };
    const mixedFlags = sellerTotalKopecks(
      makeOrder({
        items: [
          {
            productId: 'p1',
            name: 'Widget',
            quantity: 1,
            unitPrice: price,
            shipped: true,
          },
          {
            productId: 'p2',
            name: 'Gadget',
            quantity: 1,
            unitPrice: price,
            shipped: false,
          },
        ],
      }),
    );
    const allUnshipped = sellerTotalKopecks(
      makeOrder({
        items: [
          {
            productId: 'p1',
            name: 'Widget',
            quantity: 1,
            unitPrice: price,
            shipped: false,
          },
          {
            productId: 'p2',
            name: 'Gadget',
            quantity: 1,
            unitPrice: price,
            shipped: false,
          },
        ],
      }),
    );

    expect(mixedFlags).toBe(2000);
    expect(mixedFlags).toBe(allUnshipped);
  });

  it('sums fifty items of 49.99 into an exact integer', () => {
    const items = Array.from({ length: 50 }, (_, index) => ({
      productId: `p${index}`,
      name: `Widget ${index}`,
      quantity: 1,
      unitPrice: { amount: '49.99', currency: 'RUB' },
      shipped: index % 2 === 0,
    }));

    expect(sellerTotalKopecks(makeOrder({ items }))).toBe(249950);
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
          status: 'shipped',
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

  it('is true when the only item is shipped', () => {
    expect(
      isShipSettled(
        makeOrder({
          status: 'shipped',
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
    ).toBe(true);
  });

  it('is false when every item is shipped but the order is still new (read-model lag)', () => {
    expect(
      isShipSettled(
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

  it('matches status strictly: no case-folding or trimming', () => {
    expect(parseStatusFilter('NEW')).toBeNull();
    expect(parseStatusFilter('New')).toBeNull();
    expect(parseStatusFilter(' new')).toBeNull();
    expect(parseStatusFilter('new ')).toBeNull();
    expect(parseStatusFilter('PARTIALLY_SHIPPED')).toBeNull();
    expect(parseStatusFilter('shipped ')).toBeNull();
  });
});

describe('nextPollIntervalMs', () => {
  const shippedOrder = makeOrder({
    status: 'shipped',
    items: [
      {
        productId: 'p1',
        name: 'Widget',
        quantity: 1,
        unitPrice: { amount: '100.00', currency: 'RUB' },
        shipped: true,
      },
    ],
  });

  it('stops before ship was accepted, even for a new order', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: false,
        pollTimedOut: false,
        hasError: false,
        order: makeOrder({ status: 'new' }),
      }),
    ).toBe(false);
  });

  it('polls while a new order has an unshipped item', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: false,
        order: makeOrder({ status: 'new' }),
      }),
    ).toBe(2000);
  });

  it('keeps polling while order data has not arrived yet', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: false,
        order: undefined,
      }),
    ).toBe(2000);
  });

  it('stops once every item is shipped', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: false,
        order: shippedOrder,
      }),
    ).toBe(false);
  });

  it('keeps polling when items are shipped but the order status is still new', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: false,
        order: makeOrder({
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
      }),
    ).toBe(2000);
  });

  it('stops on a polling error', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: true,
        order: makeOrder({ status: 'new' }),
      }),
    ).toBe(false);
  });

  it('stops after the timeout even if the order is not finished', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: true,
        hasError: false,
        order: makeOrder({ status: 'new' }),
      }),
    ).toBe(false);
  });

  it('returns a custom interval unchanged', () => {
    expect(
      nextPollIntervalMs(
        {
          shipAccepted: true,
          pollTimedOut: false,
          hasError: false,
          order: makeOrder({ status: 'new' }),
        },
        500,
      ),
    ).toBe(500);
  });

  it('keeps polling a partially_shipped order that still has an unshipped item', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: false,
        hasError: false,
        order: makeOrder({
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
      }),
    ).toBe(2000);
  });

  it('stops when timeout and error are set at the same time', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: true,
        pollTimedOut: true,
        hasError: true,
        order: makeOrder({ status: 'new' }),
      }),
    ).toBe(false);
  });

  it('passes a zero interval through instead of falling back to the default', () => {
    expect(
      nextPollIntervalMs(
        {
          shipAccepted: true,
          pollTimedOut: false,
          hasError: false,
          order: makeOrder({ status: 'new' }),
        },
        0,
      ),
    ).toBe(0);
  });

  it('does not start polling when the ship command was never accepted, even for a settled order', () => {
    expect(
      nextPollIntervalMs({
        shipAccepted: false,
        pollTimedOut: false,
        hasError: false,
        order: shippedOrder,
      }),
    ).toBe(false);
  });
});
