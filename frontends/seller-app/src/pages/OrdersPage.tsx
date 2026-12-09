import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  formatAmount,
  PageState,
  StatusBadge,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';
import {
  parseStatusFilter,
  sellerTotalKopecks,
  SELLER_STATUS_FILTERS,
  type OrderStatus,
} from '../lib/sellerOrder';

type SellerOrderPage = components['schemas']['SellerOrderPage'];

const PAGE_SIZE = 20;

const STATUS_LABELS: Record<OrderStatus, string> = {
  new: 'Новый',
  partially_shipped: 'Частично отгружен',
  shipped: 'Отгружен',
  delivered: 'Доставлен',
};

function readPage(raw: string | null): number {
  const parsed = Number(raw ?? '1');
  if (!Number.isFinite(parsed) || parsed < 1) return 1;
  return Math.floor(parsed);
}

export function OrdersPage() {
  const api = useApiClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const page = readPage(searchParams.get('page'));
  const status = parseStatusFilter(searchParams.get('status'));
  const identityKey = useIdentityKey();

  const query = useQuery({
    queryKey: ['sellerOrders', identityKey, { page, status }],
    queryFn: () => {
      const params = new URLSearchParams({
        page: String(page),
        pageSize: String(PAGE_SIZE),
      });
      if (status) params.set('status', status);
      return api.get<SellerOrderPage>(`/seller/orders?${params.toString()}`);
    },
  });

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const total = query.data?.total ?? 0;
  const hasPrev = page > 1;
  const hasNext = page * PAGE_SIZE < total;

  const goTo = (nextPage: number) => {
    const params = new URLSearchParams(searchParams);
    params.set('page', String(nextPage));
    setSearchParams(params);
  };

  const setStatus = (next: OrderStatus | null) => {
    const params = new URLSearchParams(searchParams);
    if (next) params.set('status', next);
    else params.delete('status');
    params.set('page', '1');
    setSearchParams(params);
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant={status === null ? 'primary' : 'secondary'}
          aria-pressed={status === null}
          onClick={() => setStatus(null)}
        >
          Все
        </Button>
        {SELLER_STATUS_FILTERS.map((value) => (
          <Button
            key={value}
            variant={status === value ? 'primary' : 'secondary'}
            aria-pressed={status === value}
            onClick={() => setStatus(value)}
          >
            {STATUS_LABELS[value]}
          </Button>
        ))}
      </div>

      <PageState
        loading={query.isLoading}
        error={problem}
        empty={query.isSuccess && (query.data?.items.length ?? 0) === 0}
        emptyMessage={
          status ? 'Нет заказов с этим статусом' : 'Заказов пока нет'
        }
        onRetry={() => void query.refetch()}
      >
        <ul className="flex flex-col gap-3">
          {query.data?.items.map((order) => {
            const currency = order.items[0]?.unitPrice.currency;
            return (
              <li key={order.orderId}>
                <Link
                  to={'/orders/' + order.orderId}
                  className="block rounded-md border border-slate-200 bg-white p-4 shadow-sm transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold">
                      Заказ <code>#{order.orderId.slice(0, 8)}</code>
                    </span>
                    <StatusBadge status={order.status} />
                  </div>
                  <p className="mt-2 text-sm text-slate-600">
                    Позиций: {order.items.length}
                    {order.items.length > 0 && (
                      <>
                        {' · '}
                        {formatAmount(sellerTotalKopecks(order))} {currency}
                      </>
                    )}
                  </p>
                  <p className="mt-1 text-xs text-slate-500">
                    {new Date(order.createdAt).toLocaleString('ru-RU')}
                  </p>
                </Link>
              </li>
            );
          })}
        </ul>

        <nav
          aria-label="Постраничная навигация"
          className="mt-4 flex items-center justify-between gap-3"
        >
          <Button variant="secondary" disabled={!hasPrev} onClick={() => goTo(page - 1)}>
            Назад
          </Button>
          <span className="text-sm text-slate-500">Страница {page}</span>
          <Button variant="secondary" disabled={!hasNext} onClick={() => goTo(page + 1)}>
            Вперёд
          </Button>
        </nav>
      </PageState>
    </div>
  );
}
