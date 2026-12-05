import type { Problem } from '../api/client';
import { Button } from './Button';

export interface ProblemViewProps {
  problem: Problem;
  onRetry?: () => void;
}

export function ProblemView({ problem, onRetry }: ProblemViewProps) {
  return (
    <div role="alert" className="rounded-md border border-red-200 bg-red-50 p-4 text-sm">
      <p className="font-medium text-red-800">{problem.title}</p>
      {problem.detail && <p className="mt-1 text-red-700">{problem.detail}</p>}
      {problem.traceId && (
        <p className="mt-1 text-xs text-red-600">
          traceId: <code>{problem.traceId}</code>
        </p>
      )}
      {onRetry && (
        <div className="mt-3">
          <Button variant="secondary" onClick={onRetry}>
            Повторить
          </Button>
        </div>
      )}
    </div>
  );
}
