import { Link, NavLink, Outlet } from 'react-router-dom';
import { CartBadge } from './CartBadge';
import { DevAuthBar } from './DevAuthBar';

function navClassName({ isActive }: { isActive: boolean }): string {
  return [
    'border-b-2 px-1 py-1 text-sm font-medium',
    isActive
      ? 'border-slate-900 text-slate-900'
      : 'border-transparent text-slate-600 hover:text-slate-900',
  ].join(' ');
}

export function Layout() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
            <Link to="/" className="text-lg font-semibold">
              PythonEE · Customer
            </Link>
            <nav aria-label="Основная навигация" className="flex items-center gap-4">
              <NavLink to="/" end className={navClassName}>
                Каталог
              </NavLink>
              <CartBadge />
              <NavLink to="/orders" className={navClassName}>
                Заказы
              </NavLink>
            </nav>
          </div>
          <DevAuthBar />
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-6">
        <Outlet />
      </main>
    </div>
  );
}
