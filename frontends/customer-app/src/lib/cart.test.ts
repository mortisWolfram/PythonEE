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
    expect(cart[P1]).toEqual({ ...item(P1, 1, '100.00'), name: 'Widget' });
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

describe('parseCart edge cases', () => {
  it('keeps exactly MAX_ITEMS positions when 101 valid ones are stored', () => {
    const raw: Record<string, unknown> = {};
    for (let i = 0; i <= MAX_ITEMS; i += 1) {
      const productId = `product-${i}`;
      raw[productId] = item(productId, 1, '10.00');
    }

    const cart = parseCart(JSON.stringify(raw));

    expect(Object.keys(cart)).toHaveLength(MAX_ITEMS);
  });

  it('drops entries with invalid currency, quantity, name, amount or productId', () => {
    const raw = JSON.stringify({
      bad_currency: { ...item('p-currency', 1, '1.00'), currency: 'rub' },
      bad_zero: { ...item('p-zero', 1, '1.00'), quantity: 0 },
      bad_fractional: { ...item('p-frac', 1, '1.00'), quantity: 1.5 },
      bad_name: { productId: 'p-name', quantity: 1, addedUnitAmount: '1.00', currency: 'RUB' },
      bad_amount: { ...item('p-amount', 1, '1.00'), addedUnitAmount: '1.234' },
      bad_product_id: { ...item('p-id', 1, '1.00'), productId: '' },
    });

    expect(parseCart(raw)).toEqual({});
  });

  it('returns {} for array, null and non-JSON payloads', () => {
    expect(parseCart('[]')).toEqual({});
    expect(parseCart('null')).toEqual({});
    expect(parseCart('not json')).toEqual({});
  });
});

describe('cart quantity and item limits', () => {
  it('clamps updateQuantity(1001) to 1000 and reports quantity_limit', () => {
    const cart = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart;

    const result = updateQuantity(cart, P1, 1001);

    expect(result.error).toBe('quantity_limit');
    expect(result.cart[P1].quantity).toBe(1000);
  });

  it('removes the position when updateQuantity(..., 0) is called', () => {
    const cart = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart;

    const result = updateQuantity(cart, P1, 0);

    expect(result.error).toBeUndefined();
    expect(result.cart[P1]).toBeUndefined();
    expect(Object.keys(result.cart)).toHaveLength(0);
  });

  it('keeps the first name and sums quantity when re-adding the same productId', () => {
    const first = addItem(
      {},
      { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' },
      2,
    );
    const second = addItem(
      first.cart,
      { productId: P1, name: 'Gadget', unitAmount: '250.00', currency: 'RUB' },
      3,
    );

    expect(second.error).toBeUndefined();
    expect(second.cart[P1].name).toBe('Widget');
    expect(second.cart[P1].quantity).toBe(5);
    expect(Object.keys(second.cart)).toHaveLength(1);
  });

  it('reports items_limit for a new id at MAX_ITEMS and leaves the cart unchanged', () => {
    let cart: Cart = {};
    for (let i = 0; i < MAX_ITEMS; i += 1) {
      cart = addItem(cart, { productId: `p-${i}`, name: `Product ${i}`, unitAmount: '1.00', currency: 'RUB' }).cart;
    }

    const overflow = addItem(cart, { productId: 'p-new', name: 'New', unitAmount: '1.00', currency: 'RUB' });

    expect(overflow.error).toBe('items_limit');
    expect(Object.keys(overflow.cart)).toHaveLength(MAX_ITEMS);
    expect(overflow.cart).toBe(cart);
  });
});

describe('cart aggregates', () => {
  it('returns 0 for an empty cart', () => {
    expect(countItems({})).toBe(0);
    expect(totalKopecks({})).toBe(0);
  });

  it('computes 100.00×2 + 49.99×3 = 34997 kopecks across two positions', () => {
    const cart = addItem(
      addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }, 2).cart,
      { productId: P2, name: 'Gadget', unitAmount: '49.99', currency: 'RUB' },
      3,
    ).cart;

    expect(totalKopecks(cart)).toBe(34997);
    expect(countItems(cart)).toBe(5);
  });
});

const P3 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03';

function baseCart(): Cart {
  return addItem(
    addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }).cart,
    { productId: P2, name: 'Gadget', unitAmount: '49.99', currency: 'RUB' },
  ).cart;
}

describe('regression: fractional quantity in updateQuantity', () => {
  it('removes the position on 0.5 (same as 0)', () => {
    const cart = baseCart();

    const result = updateQuantity(cart, P1, 0.5);

    expect(result.error).toBeUndefined();
    expect(result.cart[P1]).toBeUndefined();
    expect(Object.keys(result.cart)).toHaveLength(1); // P2 survives
    expect(Object.keys(result.cart)).toContain(P2);
  });

  it('floors 1.9 down to 1', () => {
    const cart = addItem({}, { productId: P1, name: 'Widget', unitAmount: '100.00', currency: 'RUB' }, 5).cart;

    const result = updateQuantity(cart, P1, 1.9);

    expect(result.error).toBeUndefined();
    expect(result.cart[P1].quantity).toBe(1);
  });

  it('removes the position on -0.5', () => {
    const cart = baseCart();

    const result = updateQuantity(cart, P1, -0.5);

    expect(result.error).toBeUndefined();
    expect(result.cart[P1]).toBeUndefined();
    expect(Object.keys(result.cart)).toHaveLength(1);
    expect(Object.keys(result.cart)).toContain(P2);
  });
});

interface ItemInput {
  productId: string;
  name: string;
  unitAmount: string;
  currency: string;
}

const VALID_NEW_ITEM: ItemInput = {
  productId: P3,
  name: 'New Product',
  unitAmount: '100.00',
  currency: 'RUB',
};

const INVALID_ITEMS: Array<{ label: string; input: ItemInput }> = [
  { label: 'unitAmount "abc"', input: { ...VALID_NEW_ITEM, unitAmount: 'abc' } },
  { label: 'unitAmount "1.234"', input: { ...VALID_NEW_ITEM, unitAmount: '1.234' } },
  { label: 'currency "rub"', input: { ...VALID_NEW_ITEM, currency: 'rub' } },
  { label: 'productId ""', input: { ...VALID_NEW_ITEM, productId: '' } },
  { label: 'name "   "', input: { ...VALID_NEW_ITEM, name: '   ' } },
];

describe('regression: addItem rejects invalid input', () => {
  it.each(INVALID_ITEMS)('returns invalid_item and never mutates the cart for $label', ({ input }) => {
    const cart = baseCart();

    const result = addItem(cart, input);

    expect(result.error).toBe('invalid_item');
    expect(result.cart).toBe(cart); // same reference: nothing was written
    expect(Object.keys(result.cart)).toHaveLength(2);
    expect(result.cart[input.productId]).toBeUndefined(); // P3 (or "") was not added
  });

  it('keeps totalKopecks safe and unchanged after a rejected addItem', () => {
    const cart = baseCart();
    const before = totalKopecks(cart); // 100.00 * 1 + 49.99 * 1 = 14999

    const rejected = addItem(cart, { ...VALID_NEW_ITEM, unitAmount: 'abc' });

    expect(rejected.error).toBe('invalid_item');
    expect(() => totalKopecks(rejected.cart)).not.toThrow();
    expect(totalKopecks(rejected.cart)).toBe(before);
    expect(totalKopecks(rejected.cart)).toBe(14999);
  });

  it('still accepts a valid addItem right after a rejected one', () => {
    const cart = baseCart();

    const rejected = addItem(cart, { ...VALID_NEW_ITEM, unitAmount: 'abc' });
    const accepted = addItem(rejected.cart, VALID_NEW_ITEM);

    expect(rejected.error).toBe('invalid_item');
    expect(accepted.error).toBeUndefined();
    expect(accepted.cart[P3]).toEqual({ ...item(P3, 1, '100.00'), name: 'New Product' });
    expect(Object.keys(accepted.cart)).toHaveLength(3);
  });
});
