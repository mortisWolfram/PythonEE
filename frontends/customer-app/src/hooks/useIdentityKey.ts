import { useDevAuth } from '@python-ee/frontend-kit';

/** Ключ кэша, зависящий от identity: смена пользователя/роли/тенанта инвалидирует запросы. */
export function useIdentityKey(): string {
  const { identity } = useDevAuth();
  return `${identity.userId}:${identity.role}:${identity.tenantId ?? ''}`;
}
