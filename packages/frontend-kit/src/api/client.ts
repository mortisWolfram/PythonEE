import type { components } from './generated';

export type Problem = components['schemas']['Problem'];

export interface Identity {
  userId: string;
  role: 'customer' | 'seller' | 'courier';
  tenantId?: string;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly problem: Problem,
  ) {
    super(problem.title);
    this.name = 'ApiError';
  }
}

export interface ApiClientOptions {
  baseUrl?: string;
  getIdentity: () => Identity;
  getRequestId?: () => string;
  defaultTimeoutMs?: number;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  headers?: Record<string, string>;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
}

export interface ApiClient {
  request<T>(path: string, opts?: RequestOptions): Promise<T>;
  get<T>(path: string, opts?: Omit<RequestOptions, 'method' | 'body'>): Promise<T>;
  post<T>(path: string, body: unknown, opts?: Omit<RequestOptions, 'method' | 'body'>): Promise<T>;
}

const DEFAULT_TIMEOUT_MS = 10_000;

function isProblem(value: unknown): value is Problem {
  if (typeof value !== 'object' || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.type === 'string' && typeof v.title === 'string' && typeof v.status === 'number';
}

function genericProblem(status: number, detail?: string): Problem {
  return { type: 'about:blank', title: `HTTP ${status}`, status, detail };
}

export function authHeaders(identity: Identity): Record<string, string> {
  const headers: Record<string, string> = {
    'X-User-Id': identity.userId,
    'X-User-Role': identity.role,
  };
  if (identity.tenantId) headers['X-Tenant-Id'] = identity.tenantId;
  return headers;
}

export function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export function createApiClient(opts: ApiClientOptions): ApiClient {
  const baseUrl = opts.baseUrl ?? '';
  const defaultTimeoutMs = opts.defaultTimeoutMs ?? DEFAULT_TIMEOUT_MS;

  async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
    const identity = opts.getIdentity();
    const headers: Record<string, string> = {
      Accept: 'application/json',
      ...authHeaders(identity),
    };
    const requestId = opts.getRequestId?.();
    if (requestId) headers['X-Request-Id'] = requestId;
    if (init.body !== undefined) headers['Content-Type'] = 'application/json';

    if (init.method === 'POST' && !init.headers?.['Idempotency-Key']) {
      throw new Error(`POST ${path} requires Idempotency-Key header (pass via opts.headers)`);
    }
    if (init.headers) Object.assign(headers, init.headers);

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), init.timeoutMs ?? defaultTimeoutMs);
    if (init.signal) {
      if (init.signal.aborted) controller.abort();
      else init.signal.addEventListener('abort', () => controller.abort(), { once: true });
    }

    let response: Response;
    try {
      response = await fetch(`${baseUrl}${path}`, {
        method: init.method ?? 'GET',
        headers,
        body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
        signal: controller.signal,
      });
    } catch (err) {
      if (controller.signal.aborted) {
        throw new ApiError(504, genericProblem(504, 'Request timed out'));
      }
      throw new ApiError(0, genericProblem(0, (err as Error).message));
    } finally {
      clearTimeout(timer);
    }

    if (!response.ok) {
      const ct = response.headers.get('content-type') ?? '';
      let problem: Problem = genericProblem(response.status);
      if (ct.includes('application/problem+json')) {
        try {
          const parsed = await response.json();
          if (isProblem(parsed)) problem = parsed;
        } catch {
          /* keep generic */
        }
      }
      throw new ApiError(response.status, problem);
    }

    if (response.status === 204) return undefined as T;
    const ct = response.headers.get('content-type') ?? '';
    if (!ct.includes('application/json')) return (await response.text()) as unknown as T;
    return (await response.json()) as T;
  }

  return {
    request,
    get: (p, o) => request(p, { ...o, method: 'GET' }),
    post: (p, b, o) => request(p, { ...o, method: 'POST', body: b }),
  };
}
