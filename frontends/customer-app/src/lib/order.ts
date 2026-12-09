import type { components } from '@python-ee/frontend-kit';

type Order = components['schemas']['Order'];

export function newerOrder(a: Order | null, b: Order | null): Order | null {
  if (!a) return b;
  if (!b) return a;
  return b.version > a.version ? b : a;
}

/** Snapshot авторитетнее локального состояния при равной версии. */
export function selectOrder(local: Order | null, snapshot: Order | null): Order | null {
  if (!local) return snapshot;
  if (!snapshot) return local;
  return snapshot.version >= local.version ? snapshot : local;
}
