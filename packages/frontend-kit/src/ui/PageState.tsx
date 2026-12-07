import type { ReactNode } from 'react';
import type { Problem } from '../api/client';
import { ProblemView } from './ProblemView';

export interface PageStateProps {
  loading?: boolean;
  error?: Problem | null;
  empty?: boolean;
  emptyMessage?: ReactNode;
  onRetry?: () => void;
  children: ReactNode;
}

export function PageState({
  loading,
  error,
  empty,
  emptyMessage,
  onRetry,
  children,
}: PageStateProps) {
  if (loading) return <div className="p-6 text-sm text-slate-500">Загрузка…</div>;
  if (error)
    return (
      <div className="p-6">
        <ProblemView problem={error} onRetry={onRetry} />
      </div>
    );
  if (empty) return <div className="p-6 text-sm text-slate-500">{emptyMessage ?? 'Пусто'}</div>;
  return <>{children}</>;
}
