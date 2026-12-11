/**
 * Independent verification (verify/web) of API error handling in src/api/client.ts.
 *
 * The real openapi-fetch runtime is used; only the transport (globalThis.fetch) is replaced by a
 * scripted responder, and relative URLs are resolved against the dev origin (the browser does
 * this natively; Node's Request needs an absolute URL).
 *
 * Expectations (fixed before running):
 *  E-C1 Service errors `{"error": {code, message, details}}` (403/404/409/422/503) become
 *       ApiError with the HTTP status, the service message and code, and field details.
 *  E-C2 FastAPI request-validation errors (`{"detail": [{loc, msg}]}`) expose loc/msg.
 *  E-C3 A 5xx with a non-JSON body becomes ApiError(status) with "HTTP <status>" — never data.
 *  E-C4 A network failure (fetch rejects) becomes ApiError(status 0, "API unreachable …").
 *  E-C5 A 2xx returns the parsed body unchanged.
 *  E-C6 Every request goes to the same origin under /api (no absolute or external URL).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type Responder = (req: Request) => Promise<Response> | Response;
let responder: Responder;
const seen: string[] = [];

class RelRequest extends Request {
  constructor(input: RequestInfo | URL, init?: RequestInit) {
    super(typeof input === 'string' ? new URL(input, 'http://127.0.0.1:47611') : input, init);
  }
}

async function load() {
  vi.resetModules();
  return import('./client');
}

beforeEach(() => {
  seen.length = 0;
  vi.stubGlobal('Request', RelRequest);
  vi.stubGlobal('fetch', (input: Request | string) => {
    const req = typeof input === 'string' ? new RelRequest(input) : input;
    seen.push(req.url);
    return responder(req);
  });
});
afterEach(() => vi.unstubAllGlobals());

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('API client error handling', () => {
  it.each([403, 404, 409, 422, 503])('E-C1: service error %i', async (status) => {
    responder = () => json(status, { error: { code: 'x_code', message: `msg ${status}`, details: [{ loc: ['edits', 0, 'value'], msg: 'unit "kg" is not a length' }] } });
    const { api, ApiError } = await load();
    const err = await api.openProject('p1').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    const e = err as InstanceType<typeof ApiError>;
    expect(e.status).toBe(status);
    expect(e.message).toBe(`msg ${status}`);
    expect(e.code).toBe('x_code');
    expect(e.details).toEqual([{ loc: 'edits/0/value', msg: 'unit "kg" is not a length' }]);
  });

  it('E-C2: FastAPI 422 detail list', async () => {
    responder = () => json(422, { detail: [{ loc: ['body', 'edits'], msg: 'Field required', type: 'missing' }] });
    const { api, ApiError } = await load();
    const e = (await api.proposeChange('p1', { edits: [], message: 'm' }).catch((x: unknown) => x)) as InstanceType<typeof ApiError>;
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(422);
    expect(e.message).toBe('request validation failed');
    expect(e.details).toEqual([{ loc: 'body/edits', msg: 'Field required' }]);
  });

  it('E-C3: 500 with a text body', async () => {
    responder = () => new Response('Internal Server Error', { status: 500, headers: { 'content-type': 'text/plain' } });
    const { api, ApiError } = await load();
    const e = (await api.getModel('p1', null).catch((x: unknown) => x)) as InstanceType<typeof ApiError>;
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(500);
    expect(e.message).toBe('HTTP 500');
  });

  it('E-C4: network failure', async () => {
    responder = () => Promise.reject(new TypeError('fetch failed'));
    const { api, ApiError } = await load();
    const e = (await api.health().catch((x: unknown) => x)) as InstanceType<typeof ApiError>;
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(0);
    expect(e.message).toMatch(/^API unreachable/);
  });

  it('E-C5/E-C6: success passes the body through; URLs are same-origin /api', async () => {
    const body = { id: 'p1', name: 'x', head: 'abc' };
    responder = () => json(200, body);
    const { api } = await load();
    expect(await api.openProject('p 1/../x')).toEqual(body);
    await api.getModel('p1', 'rev1');
    expect(seen.every((u) => u.startsWith('http://127.0.0.1:47611/api/'))).toBe(true);
    // path parameters are encoded (no traversal out of /api/projects/{project})
    expect(seen[0]).toBe('http://127.0.0.1:47611/api/projects/p%201%2F..%2Fx');
    expect(seen[1]).toBe('http://127.0.0.1:47611/api/projects/p1/model?revision=rev1');
  });
});
