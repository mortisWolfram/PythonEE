import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  addItem,
  CART_STORAGE_KEY,
  countItems,
  parseCart,
  removeItem,
  totalKopecks,
  updateQuantity,
  type Cart,
  type CartError,
  type CartItem,
} from '../lib/cart';

export interface CartContextValue {
  items: CartItem[];
  add: (input: { productId: string; name: string; unitAmount: string; currency: string }, quantity?: number) => void;
  remove: (productId: string) => void;
  updateQuantity: (productId: string, quantity: number) => void;
  clear: () => void;
  count: number;
  totalKopecks: number;
  lastError: CartError | null;
}

const CartContext = createContext<CartContextValue | null>(null);

function readInitialCart(): Cart {
  try {
    return parseCart(localStorage.getItem(CART_STORAGE_KEY));
  } catch {
    return {};
  }
}

export function CartProvider({ children }: { children: ReactNode }) {
  const [cart, setCart] = useState<Cart>(readInitialCart);
  const [lastError, setLastError] = useState<CartError | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(CART_STORAGE_KEY, JSON.stringify(cart));
    } catch {
      /* ignore quota errors */
    }
  }, [cart]);

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== null && event.key !== CART_STORAGE_KEY) return;
      setCart(parseCart(event.newValue));
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const applyResult = useCallback((result: { cart: Cart; error?: CartError }) => {
    setCart(result.cart);
    setLastError(result.error ?? null);
  }, []);

  const add = useCallback<CartContextValue['add']>(
    (input, quantity) => {
      applyResult(addItem(cart, input, quantity));
    },
    [applyResult, cart],
  );

  const remove = useCallback(
    (productId: string) => {
      setCart(removeItem(cart, productId));
      setLastError(null);
    },
    [cart],
  );

  const update = useCallback(
    (productId: string, quantity: number) => {
      applyResult(updateQuantity(cart, productId, quantity));
    },
    [applyResult, cart],
  );

  const clear = useCallback(() => {
    setCart({});
    setLastError(null);
  }, []);

  const value = useMemo<CartContextValue>(
    () => ({
      items: Object.values(cart),
      add,
      remove,
      updateQuantity: update,
      clear,
      count: countItems(cart),
      totalKopecks: totalKopecks(cart),
      lastError,
    }),
    [cart, add, remove, update, clear, lastError],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useCart(): CartContextValue {
  const ctx = useContext(CartContext);
  if (!ctx) throw new Error('useCart must be used within CartProvider');
  return ctx;
}
