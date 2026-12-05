import { useQuery } from '@tanstack/react-query';
import { ApiError, PageState, type Problem } from '@python-ee/frontend-kit';
import type { components } from '@python-ee/frontend-kit';
import { useApiClient } from '../api/context';

type CatalogPageResponse = components['schemas']['CatalogPage'];

const PAGE_SIZE = 20;

export function CatalogPage() {
  const api = useApiClient();
  const query = useQuery({
    queryKey: ['catalog', { page: 1, pageSize: PAGE_SIZE }],
    queryFn: () =>
      api.get<CatalogPageResponse>(`/customer/catalog?page=1&pageSize=${PAGE_SIZE}`),
  });

  const problem: Problem | null =
    query.error instanceof ApiError ? query.error.problem : null;

  return (
    <PageState
      loading={query.isLoading}
      error={problem}
      empty={!query.isLoading && !problem && (query.data?.items.length ?? 0) === 0}
      emptyMessage="Товары не найдены"
      onRetry={() => void query.refetch()}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {query.data?.items.map((item) => (
          <article
            key={item.productId}
            className="rounded-md border border-slate-200 bg-white p-4 shadow-sm"
          >
            <h2 className="text-base font-semibold">{item.name}</h2>
            <p className="mt-1 text-sm text-slate-600">
              {item.price.amount} {item.price.currency}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              В наличии: {item.availableQuantity}
            </p>
          </article>
        ))}
      </div>
    </PageState>
  );
}
