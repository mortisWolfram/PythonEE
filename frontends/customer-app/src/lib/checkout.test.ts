import { describe, expect, it } from 'vitest';
import type { Cart } from './cart';
import { buildCreateOrderRequest, validateCheckout, type CheckoutValues } from './checkout';

const VALID: CheckoutValues = {
  country: 'ru',
  city: 'Москва',
  street: 'ул. Ленина',
  building: '10',
  apartment: '',
  postalCode: '101000',
  recipientName: 'Иван Иванов',
  recipientPhone: '+79991234567',
  comment: '',
};

function values(patch: Partial<CheckoutValues>): CheckoutValues {
  return { ...VALID, ...patch };
}

const CART: Cart = {
  'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01': {
    productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01',
    name: 'Widget',
    quantity: 2,
    addedUnitAmount: '100.00',
    currency: 'RUB',
  },
  'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03': {
    productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03',
    name: 'Doohickey',
    quantity: 3,
    addedUnitAmount: '49.99',
    currency: 'RUB',
  },
};

describe('validateCheckout', () => {
  it('reports all required fields when empty', () => {
    const empty: CheckoutValues = {
      country: '',
      city: '',
      street: '',
      building: '',
      apartment: '',
      postalCode: '',
      recipientName: '',
      recipientPhone: '',
      comment: '',
    };
    const errors = validateCheckout(empty);

    expect(errors.country).toBeDefined();
    expect(errors.city).toBeDefined();
    expect(errors.street).toBeDefined();
    expect(errors.building).toBeDefined();
    expect(errors.postalCode).toBeDefined();
    expect(errors.recipientName).toBeDefined();
    expect(errors.recipientPhone).toBeDefined();
    expect(Object.keys(errors)).toHaveLength(7);
  });

  it('accepts a fully valid form (empty apartment/comment are fine)', () => {
    expect(validateCheckout(VALID)).toEqual({});
    expect(validateCheckout(values({ apartment: '12', comment: 'позвонить' }))).toEqual({});
  });

  it('rejects a one-letter country and accepts two letters in any case', () => {
    expect(validateCheckout(values({ country: 'R' })).country).toBeDefined();
    expect(validateCheckout(values({ country: 'RU' }))).toEqual({});
  });

  it('rejects postalCode shorter than 3 and longer than 16', () => {
    expect(validateCheckout(values({ postalCode: '12' })).postalCode).toBeDefined();
    expect(validateCheckout(values({ postalCode: '12345678901234567' })).postalCode).toBeDefined();
  });

  it('rejects phone with spaces and accepts +79991234567', () => {
    expect(validateCheckout(values({ recipientPhone: '+7 999' })).recipientPhone).toBeDefined();
    expect(validateCheckout(values({ recipientPhone: '+79991234567' }))).toEqual({});
  });

  it('rejects a comment longer than 1000 characters', () => {
    expect(validateCheckout(values({ comment: 'a'.repeat(1001) })).comment).toBeDefined();
    expect(validateCheckout(values({ comment: 'a'.repeat(1000) }))).toEqual({});
  });

  it('rejects oversized apartment', () => {
    expect(validateCheckout(values({ apartment: 'a'.repeat(33) })).apartment).toBeDefined();
  });
});

describe('buildCreateOrderRequest', () => {
  it('maps cart items and uppercases country', () => {
    const request = buildCreateOrderRequest(CART, VALID);

    expect(request.items).toEqual([
      { productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01', quantity: 2 },
      { productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03', quantity: 3 },
    ]);
    expect(request.deliveryAddress.country).toBe('RU');
    expect(request.recipient).toEqual({ name: 'Иван Иванов', phone: '+79991234567' });
  });

  it('omits empty apartment and comment from the body', () => {
    const request = buildCreateOrderRequest(CART, VALID);

    expect('apartment' in request.deliveryAddress).toBe(false);
    expect('comment' in request).toBe(false);
    expect(JSON.stringify(request).includes('apartment')).toBe(false);
    expect(JSON.stringify(request).includes('comment')).toBe(false);
  });

  it('includes apartment and comment when provided', () => {
    const request = buildCreateOrderRequest(CART, values({ apartment: ' 42 ', comment: ' домофон' }));

    expect(request.deliveryAddress.apartment).toBe('42');
    expect(request.comment).toBe('домофон');
  });
});
