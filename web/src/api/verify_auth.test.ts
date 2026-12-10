import { describe, expect, it } from 'vitest';
import { authHeaders, bootstrapToken, TOKEN_KEY, wsProtocols } from './auth';

function env(hash: string) {
  const store = new Map<string, string>();
  const replaced: string[] = [];
  return {
    store,
    replaced,
    e: {
      location: { hash, pathname: '/ide', search: '?x=1' },
      storage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) },
      history: { replaceState: (_d: unknown, _t: string, url?: string | URL | null) => void replaced.push(String(url)) },
    },
  };
}

describe('token bootstrap (docs/api.md)', () => {
  it('moves the fragment token into session storage and clears the URL', () => {
    const { e, store, replaced } = env('#token=abc_DEF-123');
    expect(bootstrapToken(e)).toBe('abc_DEF-123');
    expect(store.get(TOKEN_KEY)).toBe('abc_DEF-123');
    expect(replaced).toEqual(['/ide?x=1']);
  });
  it('keeps an earlier token when the URL has none, and never touches history then', () => {
    const { e, store, replaced } = env('');
    store.set(TOKEN_KEY, 'old');
    expect(bootstrapToken(e)).toBe('old');
    expect(replaced).toEqual([]);
  });
  it('ignores malformed fragments', () => {
    const { e, replaced } = env('#token=<script>');
    expect(bootstrapToken(e)).toBeNull();
    expect(replaced).toEqual([]);
  });
  it('builds the header and the WebSocket subprotocol offer', () => {
    expect(authHeaders('t1')).toEqual({ Authorization: 'Bearer t1' });
    expect(authHeaders(null)).toEqual({});
    expect(wsProtocols('t1')).toEqual(['aeroforge.v1', 'aeroforge.token.t1']);
    expect(wsProtocols(null)).toEqual(['aeroforge.v1']);
  });
});
