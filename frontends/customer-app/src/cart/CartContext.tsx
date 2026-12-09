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
  add: (
    input: { productId: string; name: string; unitAmount: string; currency: string },
    quantity?: number,
  ) => void;
  remove: (productId: string) => void;
  updateQuantity: (productId: string, quantity: number) => void;
  clear: () => void;
  count: number;
  totalKopecks: number;
  lastError: CartError | null;
}

/** cart и lastError обновляются одним атомарным functional update — без гонок. */
interface CartState {
  cart: Cart;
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
  const [state, setState] = useState<CartState>(() => ({
    cart: readInitialCart(),
    lastError: null,
  }));
  const { cart, lastError } = state;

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
      setState({ cart: parseCart(event.newValue), lastError: null });
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const add = useCallback<CartContextValue['add']>((input, quantity) => {
    setState((prev) => {
      const result = addItem(prev.cart, input, quantity);
      return { cart: result.cart, lastError: result.error ?? null };
    });
  }, []);

  const remove = useCallback((productId: string) => {
    setState((prev) => ({ cart: removeItem(prev.cart, productId), lastError: null }));
  }, []);

  const update = useCallback((productId: string, quantity: number) => {
    setState((prev) => {
      const result = updateQuantity(prev.cart, productId, quantity);
      return { cart: result.cart, lastError: result.error ?? null };
    });
  }, []);

  const clear = useCallback(() => {
    setState({ cart: {}, lastError: null });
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
