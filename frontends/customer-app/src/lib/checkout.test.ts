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

  it('trims every text field and drops whitespace-only apartment/comment', () => {
    const request = buildCreateOrderRequest(
      CART,
      values({
        country: '  ru ',
        city: '  Москва  ',
        street: '  ул. Ленина  ',
        building: '  10  ',
        apartment: '   ',
        postalCode: '  101000  ',
        recipientName: '  Иван Иванов  ',
        recipientPhone: '  +79991234567  ',
        comment: '   ',
      }),
    );

    expect(request.deliveryAddress).toEqual({
      country: 'RU',
      city: 'Москва',
      street: 'ул. Ленина',
      building: '10',
      postalCode: '101000',
    });
    expect('apartment' in request.deliveryAddress).toBe(false);
    expect('comment' in request).toBe(false);
    expect(JSON.stringify(request).includes('apartment')).toBe(false);
    expect(JSON.stringify(request).includes('comment')).toBe(false);
    expect(request.recipient).toEqual({ name: 'Иван Иванов', phone: '+79991234567' });
    expect(request.items).toEqual([
      { productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01', quantity: 2 },
      { productId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03', quantity: 3 },
    ]);
  });
});

describe('validateCheckout boundaries', () => {
  it('accepts a lowercase two-letter country and uppercases it in the request', () => {
    expect(validateCheckout(values({ country: 'ru' }))).toEqual({});
    expect(buildCreateOrderRequest(CART, values({ country: 'ru' })).deliveryAddress.country).toBe('RU');
    expect(validateCheckout(values({ country: 'R' })).country).toBeDefined();
    expect(validateCheckout(values({ country: 'RUS' })).country).toBeDefined();
  });

  it('accepts digits-only phone without "+" and rejects spaced/short phones', () => {
    expect(validateCheckout(values({ recipientPhone: '89991234567' }))).toEqual({});
    expect(validateCheckout(values({ recipientPhone: '+79991234567' }))).toEqual({});
    expect(validateCheckout(values({ recipientPhone: '+7 999 123 45 67' })).recipientPhone).toBeDefined();
    expect(validateCheckout(values({ recipientPhone: '123456' })).recipientPhone).toBeDefined();
  });

  it('accepts apartment of exactly 32 characters and rejects 33', () => {
    expect(validateCheckout(values({ apartment: 'a'.repeat(32) }))).toEqual({});
    expect(validateCheckout(values({ apartment: 'a'.repeat(33) })).apartment).toBeDefined();
  });

  it('accepts city of exactly 128 characters and rejects 129', () => {
    expect(validateCheckout(values({ city: 'г'.repeat(128) }))).toEqual({});
    expect(validateCheckout(values({ city: 'г'.repeat(129) })).city).toBeDefined();
  });

  it('accepts street of exactly 256 characters and rejects 257', () => {
    expect(validateCheckout(values({ street: 'у'.repeat(256) }))).toEqual({});
    expect(validateCheckout(values({ street: 'у'.repeat(257) })).street).toBeDefined();
  });

  it('accepts building of exactly 32 characters and rejects 33', () => {
    expect(validateCheckout(values({ building: 'д'.repeat(32) }))).toEqual({});
    expect(validateCheckout(values({ building: 'д'.repeat(33) })).building).toBeDefined();
  });
});

describe('comment length is measured after trim', () => {
  it('treats 1001 spaces as an empty comment: valid and omitted from the body', () => {
    const withSpaces = values({ comment: ' '.repeat(1001) });

    expect(validateCheckout(withSpaces)).toEqual({});

    const request = buildCreateOrderRequest(CART, withSpaces);
    expect('comment' in request).toBe(false);
    expect(JSON.stringify(request).includes('comment')).toBe(false);
  });

  it('accepts 1000 "a" around whitespace (1002 raw) and trims them in the body', () => {
    const padded = values({ comment: ` ${'a'.repeat(1000)} ` });

    expect(validateCheckout(padded)).toEqual({});
    expect(buildCreateOrderRequest(CART, padded).comment).toBe('a'.repeat(1000));
  });

  it('still rejects 1001 "a" even when padded with spaces', () => {
    const padded = values({ comment: ` ${'a'.repeat(1001)} ` });

    expect(validateCheckout(padded).comment).toBeDefined();
  });
});
