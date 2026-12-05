import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';
import type { Identity } from '../api/client';

export const DEV_AUTH_STORAGE_KEY = 'python-ee.identity';

interface DevAuthContextValue {
  identity: Identity;
  setIdentity: (next: Identity) => void;
}

const DevAuthContext = createContext<DevAuthContextValue | null>(null);

function readStored(fallback: Identity): Identity {
  try {
    const raw = localStorage.getItem(DEV_AUTH_STORAGE_KEY);
    if (!raw) return fallback;
    const p = JSON.parse(raw) as Partial<Identity>;
    if (
      typeof p.userId === 'string' &&
      (p.role === 'customer' || p.role === 'seller' || p.role === 'courier')
    ) {
      return {
        userId: p.userId,
        role: p.role,
        tenantId: typeof p.tenantId === 'string' ? p.tenantId : undefined,
      };
    }
  } catch {
    /* ignore */
  }
  return fallback;
}

export function DevAuthProvider({
  defaultIdentity,
  children,
}: {
  defaultIdentity: Identity;
  children: ReactNode;
}) {
  const [identity, setIdentityState] = useState<Identity>(() => readStored(defaultIdentity));
  const setIdentity = useCallback((next: Identity) => {
    setIdentityState(next);
    try {
      localStorage.setItem(DEV_AUTH_STORAGE_KEY, JSON.stringify(next));
    } catch {
      /* ignore quota errors */
    }
  }, []);
  const value = useMemo(() => ({ identity, setIdentity }), [identity, setIdentity]);
  return <DevAuthContext.Provider value={value}>{children}</DevAuthContext.Provider>;
}

export function useDevAuth(): DevAuthContextValue {
  const ctx = useContext(DevAuthContext);
  if (!ctx) throw new Error('useDevAuth must be used within DevAuthProvider');
  return ctx;
}
