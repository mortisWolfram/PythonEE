import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  formatAmount,
  PageState,
  parseAmount,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useCart } from '../cart/CartContext';
import { useIdentityKey } from '../hooks/useIdentityKey';
import { MAX_ITEM_QUANTITY } from '../lib/cart';

type CatalogPageResponse = components['schemas']['CatalogPage'];
type CatalogItem = components['schemas']['CatalogItem'];

export function CartPage() {
  const api = useApiClient();
  const { items, remove, updateQuantity, totalKopecks } = useCart();
  const identityKey = useIdentityKey();

  const query = useQuery({
    queryKey: ['catalog', identityKey, { page: 1, pageSize: 100 }],
    queryFn: () => api.get<CatalogPageResponse>('/customer/catalog?page=1&pageSize=100'),
    enabled: items.length > 0,
  });

  if (items.length === 0) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-sm text-slate-600">Корзина пуста</p>
        <Link
          to="/"
          className="mt-3 inline-block text-sm font-medium underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
        >
          Перейти в каталог
        </Link>
      </div>
    );
  }

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;

  const catalogById = new Map<string, CatalogItem>();
  for (const entry of query.data?.items ?? []) {
    catalogById.set(entry.productId, entry);
  }

  return (
    <PageState loading={query.isLoading} error={problem} onRetry={() => void query.refetch()}>
      <ul className="flex flex-col gap-3">
        {items.map((item) => {
          const current = catalogById.get(item.productId);
          const priceChanged =
            current !== undefined && item.addedUnitAmount !== current.price.amount;
          const unavailable = query.data !== undefined && current === undefined;
          const outOfStock = current !== undefined && current.availableQuantity === 0;
          const overStock =
            current !== undefined &&
            current.availableQuantity > 0 &&
            item.quantity > current.availableQuantity;
          const maxQuantity = current
            ? Math.min(MAX_ITEM_QUANTITY, current.availableQuantity)
            : MAX_ITEM_QUANTITY;
          const lineKopecks = parseAmount(item.addedUnitAmount) * item.quantity;

          return (
            <li
              key={item.productId}
              className="rounded-md border border-slate-200 bg-white p-4 shadow-sm"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold">{item.name}</p>
                  <p className="mt-1 text-sm text-slate-600">
                    {item.addedUnitAmount} {item.currency} за шт.
                  </p>
                  {priceChanged && (
                    <p className="mt-1 text-xs font-medium text-amber-700">Цена изменилась</p>
                  )}
                  {unavailable && (
                    <p className="mt-1 text-xs font-medium text-red-600">Товар недоступен</p>
                  )}
                  {outOfStock && (
                    <p className="mt-1 text-xs font-medium text-red-600">Нет в наличии</p>
                  )}
                  {overStock && (
                    <p className="mt-1 text-xs font-medium text-amber-700">
                      Доступно только {current?.availableQuantity} шт.
                    </p>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    aria-label={`Уменьшить количество: ${item.name}`}
                    disabled={item.quantity <= 1}
                    onClick={() => updateQuantity(item.productId, item.quantity - 1)}
                    className="px-2"
                  >
                    −
                  </Button>
                  <input
                    type="number"
                    min={1}
                    max={maxQuantity}
                    value={item.quantity}
                    aria-label={`Количество: ${item.name}`}
                    disabled={outOfStock}
                    onChange={(event) => {
                      const next = event.target.valueAsNumber;
                      if (!Number.isFinite(next)) {
                        updateQuantity(item.productId, item.quantity);
                        return;
                      }
                      updateQuantity(
                        item.productId,
                        Math.min(maxQuantity, Math.max(1, Math.floor(next))),
                      );
                    }}
                    className="w-20 rounded-md border border-slate-300 px-2 py-1 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
                  />
                  <Button
                    variant="secondary"
                    aria-label={`Увеличить количество: ${item.name}`}
                    disabled={outOfStock || item.quantity >= maxQuantity}
                    onClick={() => updateQuantity(item.productId, item.quantity + 1)}
                    className="px-2"
                  >
                    +
                  </Button>
                </div>
              </div>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm font-semibold">
                  Сумма: {formatAmount(lineKopecks)} {item.currency}
                </p>
                <Button variant="danger" onClick={() => remove(item.productId)}>
                  Удалить
                </Button>
              </div>
            </li>
          );
        })}
      </ul>

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-white p-4 shadow-sm">
        <p className="text-base font-semibold">
          Итог: {formatAmount(totalKopecks)} {items[0]?.currency}
        </p>
        <Link
          to="/checkout"
          className="inline-flex items-center justify-center rounded-md bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
        >
          Оформить заказ
        </Link>
      </div>
    </PageState>
  );
}
