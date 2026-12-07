import { createContext, useContext, useMemo, type ReactNode } from 'react';
import { createApiClient, useDevAuth, type ApiClient } from '@python-ee/frontend-kit';

const ApiClientContext = createContext<ApiClient | null>(null);

export function ApiClientProvider({ children }: { children: ReactNode }) {
  const { identity } = useDevAuth();
  const client = useMemo(
    () =>
      createApiClient({
        getIdentity: () => identity,
        getRequestId: () =>
          typeof crypto !== 'undefined' && 'randomUUID' in crypto
            ? crypto.randomUUID()
            : Math.random().toString(36).slice(2),
      }),
    [identity],
  );
  return <ApiClientContext.Provider value={client}>{children}</ApiClientContext.Provider>;
}

export function useApiClient(): ApiClient {
  const ctx = useContext(ApiClientContext);
  if (!ctx) throw new Error('useApiClient must be used within ApiClientProvider');
  return ctx;
}
