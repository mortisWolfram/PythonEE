import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  formatAmount,
  PageState,
  parseAmount,
  StatusBadge,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';

type OrderPageResponse = components['schemas']['OrderPage'];

const PAGE_SIZE = 20;

function readPage(raw: string | null): number {
  const parsed = Number(raw ?? '1');
  if (!Number.isFinite(parsed) || parsed < 1) return 1;
  return Math.floor(parsed);
}

export function OrdersPage() {
  const api = useApiClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const page = readPage(searchParams.get('page'));
  const identityKey = useIdentityKey();

  const query = useQuery({
    queryKey: ['customerOrders', identityKey, { page }],
    queryFn: () =>
      api.get<OrderPageResponse>(`/customer/orders?page=${page}&pageSize=${PAGE_SIZE}`),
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

  return (
    <PageState
      loading={query.isLoading}
      error={problem}
      empty={!query.isLoading && !problem && (query.data?.items.length ?? 0) === 0}
      emptyMessage="Заказов пока нет"
      onRetry={() => void query.refetch()}
    >
      <ul className="flex flex-col gap-3">
        {query.data?.items.map((order) => (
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
                {formatAmount(parseAmount(order.totalAmount.amount))}{' '}
                {order.totalAmount.currency}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {new Date(order.createdAt).toLocaleString('ru-RU')}
              </p>
            </Link>
          </li>
        ))}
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
  );
}
