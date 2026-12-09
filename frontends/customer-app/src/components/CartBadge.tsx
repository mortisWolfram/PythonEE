import { NavLink } from 'react-router-dom';
import { useCart } from '../cart/CartContext';

export function CartBadge() {
  const { count } = useCart();

  return (
    <NavLink
      to="/cart"
      aria-label="Корзина"
      className={({ isActive }) =>
        [
          'inline-flex items-center gap-1.5 border-b-2 px-1 py-1 text-sm font-medium',
          isActive
            ? 'border-slate-900 text-slate-900'
            : 'border-transparent text-slate-600 hover:text-slate-900',
        ].join(' ')
      }
    >
      Корзина
      {count > 0 && (
        <span className="rounded-full bg-slate-900 px-1.5 py-0.5 text-xs leading-none text-white">
          {count}
        </span>
      )}
    </NavLink>
  );
}
