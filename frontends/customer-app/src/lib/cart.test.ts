import { describe, expect, it } from 'vitest';
import {
  addItem,
  countItems,
  MAX_ITEMS,
  MAX_ITEM_QUANTITY,
  parseCart,
  removeItem,
  totalKopecks,
  updateQuantity,
  type Cart,
} from './cart';

const P1 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01';
const P2 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa02';

function item(productId: string, quantity: number, amount: string) {
  return {
    productId,
    name: `Product ${productId.slice(-2)}`,
    quantity,
    addedUnitAmount: amount,
    currency: 'RUB',
  };
}

describe('addItem', () => {
  it('adds a new product with quantity 1', () => {
    const { cart, error } = addItem(
      {},
      { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' },
    );

    expect(error).toBeUndefined();
    expect(cart[P1]).toEqual(item(P1, 1, '100.00'));
  });

  it('merges duplicates by productId summing quantity', () => {
    const first = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' });
    const second = addItem(first.cart, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }, 2);

    expect(second.error).toBeUndefined();
    expect(second.cart[P1].quantity).toBe(3);
    expect(Object.keys(second.cart)).toHaveLength(1);
  });

  it('clamps quantity to 1000 and reports quantity_limit', () => {
    const base = addItem(
      {},
      { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' },
      MAX_ITEM_QUANTITY - 1,
    );
    const overflow = addItem(
      base.cart,
      { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' },
      5,
    );

    expect(overflow.error).toBe('quantity_limit');
    expect(overflow.cart[P1].quantity).toBe(MAX_ITEM_QUANTITY);
  });

  it('rejects a new product beyond 100 items without changing the cart', () => {
    let cart: Cart = {};
    for (let i = 0; i < MAX_ITEMS; i += 1) {
      const productId = `p-${i}`;
      cart = addItem(cart, { productId, name: productId, unitAmount: '1.00', currency: 'RUB' }).cart;
    }

    const overflow = addItem(cart, { productId: 'p-extra', name: 'extra', unitAmount: '1.00', currency: 'RUB' });

    expect(overflow.error).toBe('items_limit');
    expect(overflow.cart).toBe(cart);
    expect(Object.keys(overflow.cart)).toHaveLength(MAX_ITEMS);
  });
});

describe('updateQuantity', () => {
  it('removes the item when quantity is <= 0', () => {
    const cart = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart;

    expect(updateQuantity(cart, P1, 0).cart[P1]).toBeUndefined();
    expect(updateQuantity(cart, P1, -5).cart[P1]).toBeUndefined();
  });

  it('updates quantity and clamps above the limit with an error', () => {
    const cart = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart;

    const updated = updateQuantity(cart, P1, 7);
    expect(updated.error).toBeUndefined();
    expect(updated.cart[P1].quantity).toBe(7);

    const overflow = updateQuantity(cart, P1, MAX_ITEM_QUANTITY + 1);
    expect(overflow.error).toBe('quantity_limit');
    expect(overflow.cart[P1].quantity).toBe(MAX_ITEM_QUANTITY);
  });

  it('ignores unknown products', () => {
    expect(updateQuantity({}, P2, 5).cart).toEqual({});
  });
});

describe('removeItem / countItems / totalKopecks', () => {
  it('removes only the requested product', () => {
    const cart = addItem(
      addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart,
      { productId: P2, name: 'Gadget', unitAmount: '250.50', currency: 'RUB' },
    ).cart;

    const next = removeItem(cart, P1);
    expect(next[P1]).toBeUndefined();
    expect(next[P2]).toBeDefined();
    expect(cart[P1]).toBeDefined(); // original untouched
  });

  it('counts total quantity across items', () => {
    const cart = addItem(
      addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }, 3).cart,
      { productId: P2, name: 'Gadget', unitAmount: '250.50', currency: 'RUB' },
      2,
    ).cart;

    expect(countItems(cart)).toBe(5);
  });

  it('computes total in kopecks (49.99 * 3 = 14997)', () => {
    const cart = addItem(
      {},
      { productId: P1, name: 'Doohickey', unitAmount: '49.99', currency: 'RUB' },
      3,
    ).cart;

    expect(totalKopecks(cart)).toBe(14997);
  });
});

describe('parseCart', () => {
  it('returns {} for null and garbage', () => {
    expect(parseCart(null)).toEqual({});
    expect(parseCart('not json')).toEqual({});
    expect(parseCart('42')).toEqual({});
    expect(parseCart('[1,2,3]')).toEqual({});
  });

  it('keeps valid entries and silently drops invalid ones', () => {
    const raw = JSON.stringify({
      [P1]: item(P1, 2, '49.99'),
      bad_no_product: { name: 'x', quantity: 1, addedUnitAmount: '1.00', currency: 'RUB' },
      bad_name: { productId: 'p-2', quantity: 1, addedUnitAmount: '1.00', currency: 'RUB' },
      bad_quantity: { productId: 'p-3', name: 'x', quantity: 1.5, addedUnitAmount: '1.00', currency: 'RUB' },
      bad_zero: { productId: 'p-4', name: 'x', quantity: 0, addedUnitAmount: '1.00', currency: 'RUB' },
      bad_amount: { productId: 'p-5', name: 'x', quantity: 1, addedUnitAmount: '1.234', currency: 'RUB' },
      bad_currency: { productId: 'p-6', name: 'x', quantity: 1, addedUnitAmount: '1.00', currency: 'rub' },
      not_object: 'string',
    });

    const cart = parseCart(raw);

    expect(Object.keys(cart)).toEqual([P1]);
    expect(cart[P1]).toEqual(item(P1, 2, '49.99'));
  });

  it('clamps stored quantity above the limit', () => {
    const raw = JSON.stringify({
      [P1]: item(P1, MAX_ITEM_QUANTITY + 500, '100.00'),
    });

    expect(parseCart(raw)[P1].quantity).toBe(MAX_ITEM_QUANTITY);
  });
});
