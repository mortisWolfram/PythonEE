import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, createApiClient, makeIdempotencyKey, type Identity } from '../src/api/client';

type FetchImpl = (url: string, init?: RequestInit) => Promise<Response>;

const identity: Identity = {
  userId: '22222222-2222-4222-8222-222222222222',
  role: 'customer',
  tenantId: 'tenant-1',
};

function makeClient() {
  return createApiClient({
    getIdentity: () => identity,
    getRequestId: () => 'req-123',
  });
}

function stubFetch(impl: FetchImpl) {
  const mock = vi.fn<FetchImpl>(impl);
  vi.stubGlobal('fetch', mock);
  return mock;
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('createApiClient', () => {
  it('adds auth headers X-User-Id, X-User-Role, X-Tenant-Id, X-Request-Id', async () => {
    const fetchMock = stubFetch(async () => jsonResponse({ items: [] }));
    const client = makeClient();

    await client.get('/customer/catalog');

    expect(fetchMock).toHaveBeenCalledWith(
      '/customer/catalog',
      expect.objectContaining({
        method: 'GET',
        headers: expect.objectContaining({
          'X-User-Id': identity.userId,
          'X-User-Role': 'customer',
          'X-Tenant-Id': 'tenant-1',
          'X-Request-Id': 'req-123',
        }),
      }),
    );
  });

  it('rejects POST without Idempotency-Key before fetch', async () => {
    const fetchMock = stubFetch(async () => jsonResponse({ ok: true }));
    const client = makeClient();

    await expect(client.post('/customer/orders', { items: [] })).rejects.toThrow(
      /Idempotency-Key/,
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends Idempotency-Key on POST and parses JSON body', async () => {
    const fetchMock = stubFetch(async () => jsonResponse({ orderId: 'o-1' }, 202));
    const client = makeClient();

    const result = await client.post<{ orderId: string }>(
      '/customer/orders',
      { items: [] },
      { headers: { 'Idempotency-Key': 'key-1' } },
    );

    expect(result).toEqual({ orderId: 'o-1' });
    expect(fetchMock).toHaveBeenCalledWith(
      '/customer/orders',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ items: [] }),
        headers: expect.objectContaining({
          'Idempotency-Key': 'key-1',
          'Content-Type': 'application/json',
        }),
      }),
    );
  });

  it('maps application/problem+json error to ApiError with parsed problem', async () => {
    const problem = {
      type: 'about:blank',
      title: 'Conflict',
      status: 409,
      detail: 'already shipped',
    };
    stubFetch(
      async () =>
        new Response(JSON.stringify(problem), {
          status: 409,
          headers: { 'content-type': 'application/problem+json' },
        }),
    );
    const client = makeClient();

    const err: unknown = await client.get('/seller/orders/o-1').catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, problem });
  });

  it('maps non-JSON 500 response to generic Problem', async () => {
    stubFetch(
      async () =>
        new Response('<html>boom</html>', {
          status: 500,
          headers: { 'content-type': 'text/html' },
        }),
    );
    const client = makeClient();

    const err: unknown = await client.get('/customer/catalog').catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({
      status: 500,
      problem: { type: 'about:blank', title: 'HTTP 500', status: 500 },
    });
  });

  it('returns undefined for 204 No Content', async () => {
    stubFetch(async () => new Response(null, { status: 204 }));
    const client = makeClient();

    const result: unknown = await client.get('/customer/orders/o-1');

    expect(result).toBeUndefined();
  });

  it('maps network failure to ApiError with status 0', async () => {
    stubFetch(async () => {
      throw new TypeError('Failed to fetch');
    });
    const client = makeClient();

    const err: unknown = await client.get('/customer/catalog').catch((e: unknown) => e);

    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({
      status: 0,
      problem: { type: 'about:blank', title: 'HTTP 0', status: 0 },
    });
  });
});

describe('makeIdempotencyKey', () => {
  it('generates unique UUID-shaped keys', () => {
    const first = makeIdempotencyKey();
    const second = makeIdempotencyKey();

    expect(first).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    );
    expect(second).not.toBe(first);
  });
});
