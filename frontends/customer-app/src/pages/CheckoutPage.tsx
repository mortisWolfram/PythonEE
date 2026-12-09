import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMutation } from '@tanstack/react-query';
import {
  ApiError,
  Button,
  Input,
  makeIdempotencyKey,
  ProblemView,
  type components,
} from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';
import { useCart } from '../cart/CartContext';
import { buildCreateOrderRequest, validateCheckout, type CheckoutValues } from '../lib/checkout';

type OrderAccepted = components['schemas']['OrderAccepted'];
type CreateOrderRequest = components['schemas']['CreateOrderRequest'];

const INITIAL_VALUES: CheckoutValues = {
  country: 'RU',
  city: '',
  street: '',
  building: '',
  apartment: '',
  postalCode: '',
  recipientName: '',
  recipientPhone: '',
  comment: '',
};

export function CheckoutPage() {
  const api = useApiClient();
  const navigate = useNavigate();
  const { items, clear } = useCart();

  const [values, setValues] = useState<CheckoutValues>(INITIAL_VALUES);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [idempotencyKey] = useState(() => makeIdempotencyKey());

  const mutation = useMutation({
    mutationFn: (request: CreateOrderRequest) =>
      api.post<OrderAccepted>('/customer/orders', request, {
        headers: { 'Idempotency-Key': idempotencyKey },
      }),
    onSuccess: (data) => {
      clear();
      navigate('/orders/' + data.orderId);
    },
  });

  const setField = (field: keyof CheckoutValues, value: string) => {
    setValues((prev) => ({ ...prev, [field]: value }));
    setErrors((prev) => {
      if (!(field in prev)) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const submit = () => {
    const found = validateCheckout(values);
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const cart = Object.fromEntries(items.map((item) => [item.productId, item] as const));
    mutation.mutate(buildCreateOrderRequest(cart, values));
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    submit();
  };

  if (items.length === 0) {
    return (
      <div className="rounded-md border border-slate-200 bg-white p-6 shadow-sm">
        <p className="text-sm text-slate-600">Корзина пуста — оформлять нечего.</p>
        <Link
          to="/"
          className="mt-3 inline-block text-sm font-medium underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
        >
          Перейти в каталог
        </Link>
      </div>
    );
  }

  return (
    <div className="rounded-md border border-slate-200 bg-white p-6 shadow-sm">
      <h1 className="text-xl font-semibold">Оформление заказа</h1>

      {mutation.isError &&
        (mutation.error instanceof ApiError ? (
          <div className="mt-4">
            <ProblemView problem={mutation.error.problem} onRetry={submit} />
          </div>
        ) : (
          <div
            role="alert"
            className="mt-4 rounded-md border border-red-200 bg-red-50 p-4 text-sm text-red-800"
          >
            Не удалось оформить заказ. Попробуйте ещё раз.
          </div>
        ))}

      <form onSubmit={handleSubmit} className="mt-4 flex flex-col gap-4" noValidate>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Input
            label="Страна"
            maxLength={2}
            value={values.country}
            error={errors.country}
            onChange={(event) => setField('country', event.target.value)}
          />
          <Input
            label="Индекс"
            value={values.postalCode}
            error={errors.postalCode}
            onChange={(event) => setField('postalCode', event.target.value)}
          />
          <Input
            label="Город"
            value={values.city}
            error={errors.city}
            onChange={(event) => setField('city', event.target.value)}
          />
          <Input
            label="Улица"
            value={values.street}
            error={errors.street}
            onChange={(event) => setField('street', event.target.value)}
          />
          <Input
            label="Дом"
            value={values.building}
            error={errors.building}
            onChange={(event) => setField('building', event.target.value)}
          />
          <Input
            label="Квартира (необязательно)"
            value={values.apartment}
            error={errors.apartment}
            onChange={(event) => setField('apartment', event.target.value)}
          />
          <Input
            label="Имя получателя"
            value={values.recipientName}
            error={errors.recipientName}
            onChange={(event) => setField('recipientName', event.target.value)}
          />
          <Input
            label="Телефон получателя"
            type="tel"
            value={values.recipientPhone}
            error={errors.recipientPhone}
            onChange={(event) => setField('recipientPhone', event.target.value)}
          />
        </div>

        <Input
          label="Комментарий (необязательно)"
          value={values.comment}
          error={errors.comment}
          onChange={(event) => setField('comment', event.target.value)}
        />

        <div className="flex items-center gap-3">
          <Button type="submit" disabled={mutation.isPending}>
            Оформить заказ
          </Button>
          <Link to="/cart" className="text-sm font-medium underline">
            Назад в корзину
          </Link>
        </div>
      </form>
    </div>
  );
}
