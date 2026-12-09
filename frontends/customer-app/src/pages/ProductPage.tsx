import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  Input,
  PageState,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useCart } from '../cart/CartContext';
import { useIdentityKey } from '../hooks/useIdentityKey';

type CatalogItem = components['schemas']['CatalogItem'];

const MAX_PER_POSITION = 1000;
const NOT_FOUND: Problem = { type: 'about:blank', title: 'Товар не найден', status: 404 };

export function ProductPage() {
  const { productId } = useParams();
  const api = useApiClient();
  const { add, lastError } = useCart();
  const [quantity, setQuantity] = useState(1);
  const [added, setAdded] = useState(false);
  const identityKey = useIdentityKey();

  const query = useQuery({
    queryKey: ['catalog', identityKey, productId],
    queryFn: () => api.get<CatalogItem>(`/customer/catalog/${productId ?? ''}`),
    enabled: Boolean(productId),
  });

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const item = query.data ?? null;
  const maxQuantity = item
    ? Math.min(MAX_PER_POSITION, item.availableQuantity)
    : MAX_PER_POSITION;

  useEffect(() => {
    setQuantity((prev) => Math.min(prev, Math.max(1, maxQuantity)));
  }, [maxQuantity]);

  return (
    <PageState
      loading={query.isLoading}
      error={productId ? problem : NOT_FOUND}
      onRetry={() => void query.refetch()}
    >
      {item && (
        <article className="rounded-md border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="text-xl font-semibold">{item.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            Продавец: <code>{item.sellerId}</code>
          </p>
          <p className="mt-4 text-lg font-semibold">
            {item.price.amount} {item.price.currency}
          </p>
          <p className="mt-1 text-sm text-slate-600">В наличии: {item.availableQuantity}</p>

          <div className="mt-5 flex flex-wrap items-end gap-3">
            <Input
              label="Количество"
              type="number"
              min={1}
              max={maxQuantity}
              value={quantity}
              onChange={(event) => {
                const next = event.target.valueAsNumber;
                if (!Number.isFinite(next)) return;
                setQuantity(Math.min(maxQuantity, Math.max(1, Math.floor(next))));
              }}
              className="w-28"
            />
            <Button
              onClick={() => {
                add(
                  {
                    productId: item.productId,
                    name: item.name,
                    unitAmount: item.price.amount,
                    currency: item.price.currency,
                  },
                  quantity,
                );
                setAdded(true);
              }}
              disabled={item.availableQuantity === 0 || quantity < 1 || quantity > maxQuantity}
            >
              В корзину
            </Button>
          </div>

          {lastError === 'quantity_limit' && (
            <p className="mt-3 text-sm font-medium text-red-600">
              Максимум 1000 шт. на позицию
            </p>
          )}

          {lastError === 'invalid_item' && (
            <p className="mt-3 text-sm font-medium text-red-600">
              Некорректные данные товара — добавление отклонено
            </p>
          )}

          {added && (
            <p className="mt-3 text-sm text-green-700">
              Добавлено в корзину{' '}
              <Link to="/cart" className="font-medium underline">
                Перейти в корзину
              </Link>
            </p>
          )}
        </article>
      )}
    </PageState>
  );
}
