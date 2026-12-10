import { useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  makeIdempotencyKey,
  PageState,
  StatusBadge,
  type components,
  type Problem,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useIdentityKey } from '../hooks/useIdentityKey';
import {
  canMarkDelivered,
  formatAddress,
  isDeliverySettled,
  nextPollIntervalMs,
  type Delivery,
} from '../lib/delivery';

type DeliveryAccepted = components['schemas']['DeliveryAccepted'];

const POLL_TIMEOUT_MS = 60_000;

const NOT_FOUND: Problem = { type: 'about:blank', title: 'Доставка не найдена', status: 404 };

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString('ru-RU');
}

export function DeliveryPage() {
  const { deliveryId } = useParams();
  const api = useApiClient();
  const queryClient = useQueryClient();
  const identityKey = useIdentityKey();

  const [accepted, setAccepted] = useState(false);
  const [pollTimedOut, setPollTimedOut] = useState(false);

  // Один ключ идемпотентности на доставку: повторные клики/ошибки переиспользуют его.
  // deliveryId намеренно в зависимостях, хотя сама функция от него не зависит.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const deliveredKey = useMemo(() => makeIdempotencyKey(), [deliveryId]);

  const query = useQuery({
    queryKey: ['courierDelivery', identityKey, deliveryId],
    queryFn: () => api.get<Delivery>(`/courier/deliveries/${deliveryId ?? ''}`),
    enabled: Boolean(deliveryId),
    // Polling после 202: стоп при завершении, ошибке или истечении 60 секунд.
    refetchInterval: (q) =>
      nextPollIntervalMs({
        accepted,
        pollTimedOut,
        hasError: Boolean(q.state.error),
        delivery: q.state.data,
      }),
  });

  const refetch = query.refetch;

  const deliveredMutation = useMutation({
    mutationFn: () =>
      api.post<DeliveryAccepted>(
        `/courier/deliveries/${deliveryId ?? ''}/delivered`,
        undefined,
        { headers: { 'Idempotency-Key': deliveredKey } },
      ),
    onSuccess: () => {
      setAccepted(true);
      setPollTimedOut(false);
      void queryClient.invalidateQueries({ queryKey: ['courierDelivery'] });
      void queryClient.invalidateQueries({ queryKey: ['courierDeliveries'] });
    },
  });

  const resetDelivered = deliveredMutation.reset;
  useEffect(() => {
    setAccepted(false);
    setPollTimedOut(false);
    resetDelivered();
  }, [deliveryId, resetDelivered]);

  const delivery = query.data;
  const settled = delivery ? isDeliverySettled(delivery) : false;

  useEffect(() => {
    if (!accepted || settled) return;
    const timer = window.setTimeout(() => setPollTimedOut(true), POLL_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [accepted, settled]);

  const deliveredError = deliveredMutation.error;
  // 409 у courier-BFF — реальный отказ (pending_assignment/failed): показываем свежий статус.
  useEffect(() => {
    if (deliveredError instanceof ApiError && deliveredError.status === 409) void refetch();
  }, [deliveredError, refetch]);

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;
  const deliveredProblem: Problem | null =
    deliveredError instanceof ApiError ? deliveredError.problem : null;
  const isConflict = deliveredError instanceof ApiError && deliveredError.status === 409;

  return (
    <div className="flex flex-col gap-4">
      <Link to="/" className="text-sm text-slate-600 hover:text-slate-900">
        ← К списку доставок
      </Link>

      {accepted && (
        <div
          role="status"
          className="rounded-md border border-green-200 bg-green-50 p-3 text-sm text-green-800"
        >
          <p className="font-medium">Доставка принята</p>
          {pollTimedOut && !settled && (
            <p className="mt-1">Статус обновляется дольше обычного. Обновите позже.</p>
          )}
        </div>
      )}

      {deliveredProblem && (
        <div
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 p-3 text-sm"
        >
          <p className="font-medium text-red-800">
            {isConflict
              ? 'Доставку нельзя отметить: недопустимый статус'
              : deliveredProblem.title}
          </p>
          {!isConflict && deliveredProblem.detail && (
            <p className="mt-1 text-red-700">{deliveredProblem.detail}</p>
          )}
        </div>
      )}

      <PageState
        loading={query.isLoading}
        error={deliveryId ? problem : NOT_FOUND}
        onRetry={() => void refetch()}
      >
        {delivery && (
          <article className="flex flex-col gap-4">
            <header className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h1 className="text-xl font-semibold">
                  Доставка <code>#{delivery.deliveryId.slice(0, 8)}</code>
                </h1>
                <StatusBadge status={delivery.status} />
              </div>

              <dl className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-500">
                {delivery.assignedAt && (
                  <div>
                    <dt className="inline font-medium text-slate-600">Назначена: </dt>
                    <dd className="inline">{formatDateTime(delivery.assignedAt)}</dd>
                  </div>
                )}
                {delivery.deliveredAt && (
                  <div>
                    <dt className="inline font-medium text-slate-600">Доставлена: </dt>
                    <dd className="inline">{formatDateTime(delivery.deliveredAt)}</dd>
                  </div>
                )}
              </dl>
            </header>

            <section className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
              <h2 className="text-sm font-semibold">Адрес</h2>
              <p className="mt-2 text-sm text-slate-700">{formatAddress(delivery.address)}</p>
              <h2 className="mt-4 text-sm font-semibold">Получатель</h2>
              <p className="mt-2 text-sm text-slate-700">{delivery.recipient.name}</p>
              <p className="mt-1 text-sm text-slate-600">{delivery.recipient.phone}</p>
            </section>

            <section className="rounded-md border border-slate-200 bg-white p-4 shadow-sm">
              <h2 className="text-sm font-semibold">Состав заказа</h2>
              <ul className="mt-2 flex flex-col gap-2">
                {delivery.orderSummary.items.map((item) => (
                  <li key={item.productId} className="text-sm text-slate-700">
                    {item.name} × {item.quantity}
                  </li>
                ))}
              </ul>
              <p className="mt-3 border-t border-slate-100 pt-3 text-sm text-slate-600">
                Позиций: {delivery.orderSummary.itemsCount}
              </p>
            </section>

            <div className="flex flex-wrap items-center gap-3">
              <Button variant="secondary" onClick={() => void refetch()}>
                Обновить
              </Button>
              {canMarkDelivered(delivery) && (
                <Button
                  onClick={() => deliveredMutation.mutate()}
                  disabled={deliveredMutation.isPending}
                >
                  Доставлено
                </Button>
              )}
            </div>
          </article>
        )}
      </PageState>
    </div>
  );
}
