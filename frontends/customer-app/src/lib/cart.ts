import { parseAmount } from '@python-ee/frontend-kit';

export interface CartItem {
  productId: string;
  name: string;
  quantity: number;
  addedUnitAmount: string;
  currency: string;
}

export type Cart = Record<string, CartItem>;

export type CartError = 'quantity_limit' | 'items_limit' | 'invalid_item';

export interface CartResult {
  cart: Cart;
  error?: CartError;
}

export const CART_STORAGE_KEY = 'python-ee.cart';
export const MAX_ITEM_QUANTITY = 1000;
export const MAX_ITEMS = 100;

const AMOUNT_RE = /^\d+(\.\d{1,2})?$/;
const CURRENCY_RE = /^[A-Z]{3}$/;

function normalizeQuantity(quantity: number): number {
  if (!Number.isFinite(quantity)) return 1;
  return Math.max(1, Math.floor(quantity));
}

function setQuantity(cart: Cart, productId: string, quantity: number): CartResult {
  const existing = cart[productId];
  if (!existing) return { cart };
  const clamped = Math.min(quantity, MAX_ITEM_QUANTITY);
  const next: Cart = { ...cart, [productId]: { ...existing, quantity: clamped } };
  return quantity > MAX_ITEM_QUANTITY ? { cart: next, error: 'quantity_limit' } : { cart: next };
}

export function addItem(
  cart: Cart,
  input: { productId: string; name: string; unitAmount: string; currency: string },
  quantity = 1,
): CartResult {
  if (
    !input.productId.trim() ||
    !input.name.trim() ||
    !AMOUNT_RE.test(input.unitAmount) ||
    !CURRENCY_RE.test(input.currency)
  ) {
    return { cart, error: 'invalid_item' };
  }
  const qty = normalizeQuantity(quantity);
  const existing = cart[input.productId];

  if (!existing && Object.keys(cart).length >= MAX_ITEMS) {
    return { cart, error: 'items_limit' };
  }

  if (existing) {
    return setQuantity(cart, input.productId, existing.quantity + qty);
  }

  const next: Cart = {
    ...cart,
    [input.productId]: {
      productId: input.productId,
      name: input.name,
      quantity: Math.min(qty, MAX_ITEM_QUANTITY),
      addedUnitAmount: input.unitAmount,
      currency: input.currency,
    },
  };
  return qty > MAX_ITEM_QUANTITY
    ? { cart: next, error: 'quantity_limit' }
    : { cart: next };
}

export function updateQuantity(cart: Cart, productId: string, quantity: number): CartResult {
  if (!cart[productId]) return { cart };
  if (!Number.isFinite(quantity)) return { cart };
  const normalized = Math.floor(quantity);
  if (normalized <= 0) return { cart: removeItem(cart, productId) };
  return setQuantity(cart, productId, normalized);
}

export function removeItem(cart: Cart, productId: string): Cart {
  if (!(productId in cart)) return cart;
  const next: Cart = { ...cart };
  delete next[productId];
  return next;
}

export function parseCart(raw: string | null): Cart {
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return {};

  const result: Cart = {};
  let kept = 0;
  for (const value of Object.values(parsed as Record<string, unknown>)) {
    if (kept >= MAX_ITEMS) break;
    if (typeof value !== 'object' || value === null || Array.isArray(value)) continue;
    const item = value as Record<string, unknown>;
    const { productId, name, quantity, addedUnitAmount, currency } = item;

    if (typeof productId !== 'string' || productId.length === 0) continue;
    if (typeof name !== 'string') continue;
    if (typeof quantity !== 'number' || !Number.isInteger(quantity) || quantity < 1) continue;
    if (typeof addedUnitAmount !== 'string' || !AMOUNT_RE.test(addedUnitAmount)) continue;
    if (typeof currency !== 'string' || !CURRENCY_RE.test(currency)) continue;

    result[productId] = {
      productId,
      name,
      quantity: Math.min(quantity, MAX_ITEM_QUANTITY),
      addedUnitAmount,
      currency,
    };
    kept += 1;
  }
  return result;
}

export function countItems(cart: Cart): number {
  let count = 0;
  for (const item of Object.values(cart)) count += item.quantity;
  return count;
}

export function totalKopecks(cart: Cart): number {
  let total = 0;
  for (const item of Object.values(cart)) {
    total += parseAmount(item.addedUnitAmount) * item.quantity;
  }
  return total;
}
