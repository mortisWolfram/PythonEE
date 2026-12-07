import type { components } from '../api/generated';

type OrderStatus = components['schemas']['OrderStatus'];
type DeliveryStatus = components['schemas']['DeliveryStatus'];

export interface StatusBadgeProps {
  status: OrderStatus | DeliveryStatus;
}

const STATUS_META: Record<OrderStatus | DeliveryStatus, { label: string; className: string }> = {
  new: { label: 'Новый', className: 'bg-slate-100 text-slate-700' },
  partially_shipped: { label: 'Частично отгружен', className: 'bg-amber-100 text-amber-800' },
  shipped: { label: 'Отгружен', className: 'bg-blue-100 text-blue-800' },
  delivered: { label: 'Доставлен', className: 'bg-green-100 text-green-800' },
  pending_assignment: { label: 'Ожидает курьера', className: 'bg-amber-100 text-amber-800' },
  assigned: { label: 'Назначен курьер', className: 'bg-blue-100 text-blue-800' },
  picked_up: { label: 'В пути', className: 'bg-indigo-100 text-indigo-800' },
  failed: { label: 'Провал доставки', className: 'bg-red-100 text-red-800' },
};

export function StatusBadge({ status }: StatusBadgeProps) {
  const meta = STATUS_META[status];
  return (
    <span
      data-status={status}
      className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${meta.className}`}
    >
      {meta.label}
    </span>
  );
}
