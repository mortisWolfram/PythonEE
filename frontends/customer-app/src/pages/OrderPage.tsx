import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ApiError,
  authHeaders,
  Button,
  formatAmount,
  PageState,
  parseAmount,
  StatusBadge,
  useDevAuth,
  useSSE,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';
import { newerOrder, selectOrder } from '../lib/order';

type Order = components['schemas']['Order'];
type OrderStatus = components['schemas']['OrderStatus'];
type OrderStatusEvent = components['schemas']['OrderStatusEvent'];

const STEPS: readonly OrderStatus[] = ['new', 'partially_shipped', 'shipped', 'delivered'];

const STEP_LABELS: Record<OrderStatus, string> = {
  new: 'Новый',
  partially_shipped: 'Частично отгружен',
  shipped: 'Отгружен',
  delivered: 'Доставлен',
};

const NOT_FOUND: Problem = { type: 'about:blank', title: 'Заказ не найден', status: 404 };

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString('ru-RU');
}

export function OrderPage() {
  const { orderId } = useParams();
  const api = useApiClient();
  const { identity } = useDevAuth();
  const identityKey = useIdentityKey();

  const [order, setOrder] = useState<Order | null>(null);
  const [lastEventId, setLastEventId] = useState<string | null>(null);

  useEffect(() => {
    setOrder(null);
    setLastEventId(null);
  }, [orderId]);

  const query = useQuery({
    queryKey: ['customerOrder', identityKey, orderId],
    queryFn: () => api.get<Order>(`/customer/orders/${orderId ?? ''}`),
    enabled: Boolean(orderId),
  });

  const sse = useSSE<OrderStatusEvent>(
    orderId && query.data ? `/customer/orders/${orderId}/stream` : null,
    {
      headers: authHeaders(identity),
      reconnectKey: `${identity.userId}:${identity.role}:${identity.tenantId ?? ''}`,
      onEvent: (event, lastId) => {
        setOrder((prev) => {
          const base = newerOrder(prev, query.data ?? null);
          if (!base || event.version <= base.version) return prev;
          return { ...base, status: event.status, version: event.version };
        });
        const base = newerOrder(order, query.data ?? null);
        if (base && event.version > base.version) void query.refetch();
        setLastEventId(lastId);
      },
    },
  );

  const queryError = query.error;
  const refetch = query.refetch;
  useEffect(() => {
    if (sse.state !== 'error') return;
    if (queryError instanceof ApiError && queryError.status >= 400 && queryError.status < 500) return;
    const timer = window.setInterval(() => void refetch(), 5000);
    return () => window.clearInterval(timer);
  }, [sse.state, queryError, refetch]);

  useEffect(() => {
    if (query.data) setOrder((prev) => selectOrder(prev, query.data));
  }, [query.data]);

  const current = selectOrder(order, query.data ?? null);
  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const currentIndex = current ? STEPS.indexOf(current.status) : -1;

  return (
    <PageState
      loading={query.isLoading && !current}
      error={orderId ? problem : NOT_FOUND}
      onRetry={() => void query.refetch()}
    >
      {current && (
        <article className="flex flex-col gap-4">
          <header className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h1 className="text-xl font-semibold">
                Заказ <code>#{current.orderId.slice(0, 8)}</code>
              </h1>
              <StatusBadge status={current.status} />
            </div>

            <ol className="mt-4 flex flex-wrap gap-2">
              {STEPS.map((step, index) => {
                const isActive = index === currentIndex;
                const isDone = index < currentIndex;
                return (
                  <li
                    key={step}
                    className={[
                      'rounded-md border px-3 py-1.5 text-xs font-medium',
                      isActive
                        ? 'border-slate-900 bg-slate-900 text-white'
                        : isDone
                          ? 'border-green-300 bg-green-50 text-green-800'
                          : 'border-slate-200 bg-white text-slate-400',
                    ].join(' ')}
                  >
                    {index + 1}. {STEP_LABELS[step]}
                  </li>
                );
              })}
            </ol>

            <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500">
              <div>
                <dt className="inline font-medium text-slate-600">Создан: </dt>
                <dd className="inline">{formatDateTime(current.createdAt)}</dd>
              </div>
              {current.shippedAt && (
                <div>
                  <dt className="inline font-medium text-slate-600">Отгружен: </dt>
                  <dd className="inline">{formatDateTime(current.shippedAt)}</dd>
                </div>
              )}
              {current.deliveredAt && (
                <div>
                  <dt className="inline font-medium text-slate-600">Доставлен: </dt>
                  <dd className="inline">{formatDateTime(current.deliveredAt)}</dd>
                </div>
              )}
            </dl>
          </header>

          <section className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="text-sm font-semibold">Состав заказа</h2>
            <ul className="mt-2 flex flex-col gap-2">
              {current.items.map((item) => (
                <li
                  key={item.productId}
                  className="flex flex-wrap items-center justify-between gap-2 text-sm"
                >
                  <span className="text-slate-700">
                    {item.name} × {item.quantity}
                  </span>
                  <span className="text-slate-600">
                    {formatAmount(parseAmount(item.unitPrice.amount) * item.quantity)}{' '}
                    {item.unitPrice.currency}
                  </span>
                  <span
                    className={
                      item.shipped
                        ? 'text-xs font-medium text-green-700'
                        : 'text-xs font-medium text-amber-700'
                    }
                  >
                    {item.shipped ? 'Отгружен' : 'Ожидает отгрузки'}
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 border-t border-slate-100 pt-3 text-sm font-semibold">
              Итог: {formatAmount(parseAmount(current.totalAmount.amount))}{' '}
              {current.totalAmount.currency}
            </p>
          </section>

          <div className="flex items-center gap-3">
            <Button variant="secondary" onClick={() => void query.refetch()}>
              Обновить
            </Button>
          </div>

          <details className="rounded-md border border-slate-200 bg-white p-3 text-xs text-slate-600">
            <summary className="cursor-pointer font-medium">SSE</summary>
            <dl className="mt-2 grid grid-cols-1 gap-1 sm:grid-cols-3">
              <div>
                <dt className="inline font-medium text-slate-700">state: </dt>
                <dd className="inline">{sse.state}</dd>
              </div>
              <div>
                <dt className="inline font-medium text-slate-700">version: </dt>
                <dd className="inline">{current.version}</dd>
              </div>
              <div>
                <dt className="inline font-medium text-slate-700">lastEventId: </dt>
                <dd className="inline">{lastEventId ?? '—'}</dd>
              </div>
            </dl>
          </details>
        </article>
      )}
    </PageState>
  );
}
