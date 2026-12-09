import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  formatAmount,
  makeIdempotencyKey,
  PageState,
  parseAmount,
  StatusBadge,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';
import {
  canShip,
  isShipSettled,
  sellerTotalKopecks,
  type SellerOrder,
} from '../lib/sellerOrder';

type ShipAccepted = components['schemas']['ShipAccepted'];

const POLL_INTERVAL_MS = 2000;
const POLL_TIMEOUT_MS = 60_000;

const NOT_FOUND: Problem = { type: 'about:blank', title: 'Заказ не найден', status: 404 };

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString('ru-RU');
}

export function OrderPage() {
  const { orderId } = useParams();
  const api = useApiClient();
  const queryClient = useQueryClient();
  const identityKey = useIdentityKey();

  const [shipAccepted, setShipAccepted] = useState(false);
  const [pollTimedOut, setPollTimedOut] = useState(false);

  // Один ключ идемпотентности на заказ: повторные клики/ошибки переиспользуют его.
  // orderId намеренно в зависимостях, хотя сама функция от него не зависит.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const shipKey = useMemo(() => makeIdempotencyKey(), [orderId]);

  const query = useQuery({
    queryKey: ['sellerOrder', identityKey, orderId],
    queryFn: () => api.get<SellerOrder>(`/seller/orders/${orderId ?? ''}`),
    enabled: Boolean(orderId),
    // Polling после 202: стоп при завершении, ошибке или истечении 60 секунд.
    refetchInterval: (q) => {
      if (!shipAccepted || pollTimedOut) return false;
      if (q.state.error) return false;
      const data = q.state.data;
      if (data && isShipSettled(data)) return false;
      return POLL_INTERVAL_MS;
    },
  });

  const refetch = query.refetch;

  const shipMutation = useMutation({
    mutationFn: () =>
      api.post<ShipAccepted>(`/seller/orders/${orderId ?? ''}/ship`, undefined, {
        headers: { 'Idempotency-Key': shipKey },
      }),
    onSuccess: () => {
      setShipAccepted(true);
      setPollTimedOut(false);
      void queryClient.invalidateQueries({ queryKey: ['sellerOrder'] });
      void queryClient.invalidateQueries({ queryKey: ['sellerOrders'] });
    },
  });

  const resetShip = shipMutation.reset;
  useEffect(() => {
    setShipAccepted(false);
    setPollTimedOut(false);
    resetShip();
  }, [orderId, resetShip]);

  const order = query.data;
  const settled = order ? isShipSettled(order) : false;

  useEffect(() => {
    if (!shipAccepted || settled) return;
    const timer = window.setTimeout(() => setPollTimedOut(true), POLL_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [shipAccepted, settled]);

  const shipError = shipMutation.error;
  useEffect(() => {
    if (shipError instanceof ApiError && shipError.status === 409) void refetch();
  }, [shipError, refetch]);

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const shipProblem: Problem | null =
    shipError instanceof ApiError ? shipError.problem : null;
  const isConflict = shipError instanceof ApiError && shipError.status === 409;
  const currency = order?.items[0]?.unitPrice.currency;

  return (
    <div className="flex flex-col gap-4">
      <Link to="/" className="text-sm text-slate-600 hover:text-slate-900">
        ← К списку заказов
      </Link>

      {shipAccepted && (
        <div
          role="status"
          className="rounded-md border border-green-200 bg-green-50 p-3 text-sm text-green-800"
        >
          <p className="font-medium">Отгрузка принята</p>
          {pollTimedOut && !settled && (
            <p className="mt-1">Статус обновляется дольше обычного. Обновите позже.</p>
          )}
        </div>
      )}

      {shipProblem && (
        <div
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 p-3 text-sm"
        >
          <p className="font-medium text-red-800">
            {isConflict ? 'Заказ уже отгружен или изменился' : shipProblem.title}
          </p>
          {!isConflict && shipProblem.detail && (
            <p className="mt-1 text-red-700">{shipProblem.detail}</p>
          )}
        </div>
      )}

      <PageState
        loading={query.isLoading}
        error={orderId ? problem : NOT_FOUND}
        onRetry={() => void refetch()}
      >
        {order && (
          <article className="flex flex-col gap-4">
            <header className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h1 className="text-xl font-semibold">
                  Заказ <code>#{order.orderId.slice(0, 8)}</code>
                </h1>
                <StatusBadge status={order.status} />
              </div>

              <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500">
                <div>
                  <dt className="inline font-medium text-slate-600">Создан: </dt>
                  <dd className="inline">{formatDateTime(order.createdAt)}</dd>
                </div>
                {order.shippedAt && (
                  <div>
                    <dt className="inline font-medium text-slate-600">Отгружен: </dt>
                    <dd className="inline">{formatDateTime(order.shippedAt)}</dd>
                  </div>
                )}
                {order.deliveredAt && (
                  <div>
                    <dt className="inline font-medium text-slate-600">Доставлен: </dt>
                    <dd className="inline">{formatDateTime(order.deliveredAt)}</dd>
                  </div>
                )}
              </dl>
            </header>

            <section className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
              <h2 className="text-sm font-semibold">Ваши позиции</h2>
              <ul className="mt-2 flex flex-col gap-2">
                {order.items.map((item) => (
                  <li
                    key={item.productId}
                    className="flex flex-wrap items-center justify-between gap-2 text-sm"
                  >
                    <span className="text-slate-700">
                      {item.name} × {item.quantity}
                    </span>
                    <span className="text-slate-600">
                      {formatAmount(parseAmount(item.unitPrice.amount))}{' '}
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
              {order.items.length > 0 && (
                <p className="mt-3 border-t border-slate-100 pt-3 text-sm font-semibold">
                  Сумма по вашим позициям: {formatAmount(sellerTotalKopecks(order))}{' '}
                  {currency}
                </p>
              )}
            </section>

            <div className="flex flex-wrap items-center gap-3">
              <Button variant="secondary" onClick={() => void refetch()}>
                Обновить
              </Button>
              {canShip(order) && (
                <Button
                  onClick={() => shipMutation.mutate()}
                  disabled={shipMutation.isPending}
                >
                  Отгрузить
                </Button>
              )}
            </div>
          </article>
        )}
      </PageState>
    </div>
  );
}
