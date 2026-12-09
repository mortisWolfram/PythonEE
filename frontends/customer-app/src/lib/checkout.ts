import type { components } from '@python-ee/frontend-kit';
import type { Cart } from './cart';

export interface CheckoutValues {
  country: string;
  city: string;
  street: string;
  building: string;
  apartment: string;
  postalCode: string;
  recipientName: string;
  recipientPhone: string;
  comment: string;
}

type CreateOrderRequest = components['schemas']['CreateOrderRequest'];

function lengthIn(value: string): number {
  return value.trim().length;
}

function checkRange(
  errors: Record<string, string>,
  field: keyof CheckoutValues,
  value: string,
  min: number,
  max: number,
  message: string,
): void {
  const len = lengthIn(value);
  if (len < min || len > max) errors[field] = message;
}

export function validateCheckout(values: CheckoutValues): Record<string, string> {
  const errors: Record<string, string> = {};

  if (!/^[A-Za-z]{2}$/.test(values.country.trim())) {
    errors.country = 'Укажите код страны: ровно 2 буквы (например, RU)';
  }
  checkRange(errors, 'city', values.city, 1, 128, 'Город: от 1 до 128 символов');
  checkRange(errors, 'street', values.street, 1, 256, 'Улица: от 1 до 256 символов');
  checkRange(errors, 'building', values.building, 1, 32, 'Дом: от 1 до 32 символов');
  if (lengthIn(values.apartment) > 32) {
    errors.apartment = 'Квартира: не более 32 символов';
  }
  checkRange(errors, 'postalCode', values.postalCode, 3, 16, 'Индекс: от 3 до 16 символов');
  checkRange(errors, 'recipientName', values.recipientName, 1, 256, 'Имя получателя: от 1 до 256 символов');
  if (!/^\+?[0-9]{7,15}$/.test(values.recipientPhone.trim())) {
    errors.recipientPhone = 'Телефон: 7–15 цифр, опционально с «+» в начале';
  }
  if (values.comment.trim().length > 1000) {
    errors.comment = 'Комментарий: не более 1000 символов';
  }

  return errors;
}

export function buildCreateOrderRequest(cart: Cart, values: CheckoutValues): CreateOrderRequest {
  const items = Object.values(cart).map((item) => ({
    productId: item.productId,
    quantity: item.quantity,
  }));

  const deliveryAddress: components['schemas']['Address'] = {
    country: values.country.trim().toUpperCase(),
    city: values.city.trim(),
    street: values.street.trim(),
    building: values.building.trim(),
    postalCode: values.postalCode.trim(),
  };
  const apartment = values.apartment.trim();
  if (apartment) deliveryAddress.apartment = apartment;

  const request: CreateOrderRequest = {
    items,
    deliveryAddress,
    recipient: {
      name: values.recipientName.trim(),
      phone: values.recipientPhone.trim(),
    },
  };
  const comment = values.comment.trim();
  if (comment) request.comment = comment;

  return request;
}
