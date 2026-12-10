import { Link, useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  PageState,
  StatusBadge,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';
import {
  parsePage,
  parseStatusFilter,
  COURIER_STATUS_FILTERS,
  type Delivery,
  type DeliveryStatus,
} from '../lib/delivery';

type CourierDeliveryPage = components['schemas']['DeliveryPage'];

const PAGE_SIZE = 20;

const STATUS_LABELS: Record<DeliveryStatus, string> = {
  pending_assignment: 'Ожидает курьера',
  assigned: 'Назначен курьер',
  picked_up: 'В пути',
  delivered: 'Доставлен',
  failed: 'Провал доставки',
};

function cardDate(delivery: Delivery): string | null {
  const value = delivery.deliveredAt ?? delivery.assignedAt;
  return value ? new Date(value).toLocaleString('ru-RU') : null;
}

function listEmptyMessage(page: number, status: DeliveryStatus | null): string {
  // Пустая страница за пределами total не означает, что доставок нет вовсе.
  if (page > 1) return 'На этой странице доставок нет';
  return status ? 'Нет доставок с этим статусом' : 'Доставок пока нет';
}

export function DeliveriesPage() {
  const api = useApiClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const page = parsePage(searchParams.get('page'));
  const status = parseStatusFilter(searchParams.get('status'));
  const identityKey = useIdentityKey();

  const query = useQuery({
    queryKey: ['courierDeliveries', identityKey, { page, status }],
    queryFn: () => {
      const params = new URLSearchParams({
        page: String(page),
        pageSize: String(PAGE_SIZE),
      });
      if (status) params.set('status', status);
      return api.get<CourierDeliveryPage>(`/courier/deliveries?${params.toString()}`);
    },
  });

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const total = query.data?.total ?? 0;
  const hasPrev = page > 1;
  const hasNext = page * PAGE_SIZE < total;
  const emptyMessage = listEmptyMessage(page, status);
  const isEmpty = query.isSuccess && (query.data?.items.length ?? 0) === 0;
  // Пустая страница за пределами total: рендерим сообщение внутри children,
  // чтобы сохранить навигацию (PageState при empty заменяет children целиком).
  const isEmptyPage = isEmpty && page > 1;

  const goTo = (nextPage: number) => {
    const params = new URLSearchParams(searchParams);
    params.set('page', String(nextPage));
    setSearchParams(params);
  };

  const setStatus = (next: DeliveryStatus | null) => {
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
        {COURIER_STATUS_FILTERS.map((value) => (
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
        empty={isEmpty && page === 1}
        emptyMessage={emptyMessage}
        onRetry={() => void query.refetch()}
      >
        {isEmptyPage ? (
          <p className="p-6 text-sm text-slate-500">{emptyMessage}</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {query.data?.items.map((delivery) => {
              const date = cardDate(delivery);
              return (
                <li key={delivery.deliveryId}>
                  <Link
                    to={'/deliveries/' + delivery.deliveryId}
                    className="block rounded-md border border-slate-200 bg-white p-4 shadow-sm transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold">
                        Доставка <code>#{delivery.deliveryId.slice(0, 8)}</code>
                      </span>
                      <StatusBadge status={delivery.status} />
                    </div>
                    <p className="mt-2 text-sm text-slate-600">
                      Заказ <code>#{delivery.orderId.slice(0, 8)}</code>
                      {' · '}
                      Позиций: {delivery.orderSummary.itemsCount}
                    </p>
                    <p className="mt-1 text-sm text-slate-600">
                      {delivery.address.city}, {delivery.address.street}
                    </p>
                    {date && <p className="mt-1 text-xs text-slate-500">{date}</p>}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}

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
