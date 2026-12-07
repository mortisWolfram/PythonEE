import { useEffect, useRef, useState } from 'react';
import { fetchEventSource, type EventSourceMessage } from '@microsoft/fetch-event-source';

export type SseState = 'idle' | 'connecting' | 'open' | 'error' | 'closed';

export interface UseSSEOptions<T> {
  headers: Record<string, string>;
  onEvent: (data: T, lastId: string | null) => void;
  onError?: (err: unknown) => void;
  /** Backoff schedule in ms; on exceeding, state -> 'error'. */
  backoffMs?: number[];
  /** Changing identity/token must re-create the stream. */
  reconnectKey?: string;
}

const DEFAULT_BACKOFF_MS = [1_000, 2_000, 4_000, 8_000, 16_000];

class FatalSseError extends Error {
  constructor(public readonly cause?: unknown) {
    super('fatal-sse-error');
  }
}

export function useSSE<T>(url: string | null, opts: UseSSEOptions<T>): { state: SseState } {
  const [state, setState] = useState<SseState>(url ? 'connecting' : 'idle');
  const optsRef = useRef(opts);
  optsRef.current = opts;
  // Declared here so a changed identity/token re-runs the effect below:
  // the old stream is aborted and a new one opens with fresh headers.
  const reconnectKey = opts.reconnectKey;

  useEffect(() => {
    if (!url) {
      setState('idle');
      return;
    }

    const backoff = optsRef.current.backoffMs ?? DEFAULT_BACKOFF_MS;
    const controller = new AbortController();
    let attempt = 0;
    let closed = false;
    let lastId: string | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    setState('connecting');

    const run = async () => {
      const headers: Record<string, string> = { ...optsRef.current.headers };
      if (lastId) headers['Last-Event-ID'] = lastId;
      try {
        await fetchEventSource(url, {
          headers,
          signal: controller.signal,
          openWhenHidden: true,
          async onopen(response) {
            if (response.ok && response.headers.get('content-type')?.includes('text/event-stream')) {
              attempt = 0;
              setState('open');
              return;
            }
            if ([401, 403, 404].includes(response.status)) {
              throw new FatalSseError(new Error(`SSE ${response.status}`));
            }
            throw new Error(`SSE unexpected status ${response.status}`);
          },
          onmessage(msg: EventSourceMessage) {
            if (msg.id) lastId = msg.id;
            if (msg.event === 'status' && msg.data) {
              try {
                optsRef.current.onEvent(JSON.parse(msg.data) as T, lastId);
              } catch (err) {
                optsRef.current.onError?.(err);
              }
            }
          },
          onclose() {
            if (!closed) throw new Error('SSE closed by server');
          },
          onerror(err) {
            optsRef.current.onError?.(err);
            throw err;
          },
        });
      } catch (err) {
        if (closed) return;
        if (err instanceof FatalSseError) {
          setState('error');
          return;
        }
        attempt += 1;
        if (attempt > backoff.length) {
          setState('error');
          return;
        }
        const delay = backoff[attempt - 1] ?? backoff[backoff.length - 1];
        retryTimer = setTimeout(() => {
          if (!closed) void run();
        }, delay);
      }
    };

    void run();

    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      controller.abort();
      setState('closed');
    };
  }, [url, reconnectKey]);

  return { state };
}
