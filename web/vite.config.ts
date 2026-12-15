import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';
import { CSP_PLACEHOLDER, cspString } from './csp.ts';

// Reserved local ports (ARCHITECTURE.md "Ports and storage"): API 47610, UI 47611.
// The UI binds 127.0.0.1 only and fails instead of silently moving to another port.
const API_ORIGIN = process.env.AEROFORGE_API_ORIGIN ?? 'http://127.0.0.1:47610';
// The origin the browser loads the built UI from (and reaches /api through); baked into the
// build's Content-Security-Policy. Default: the reserved UI port, where `vite preview` serves it.
const UI_ORIGIN = process.env.AEROFORGE_UI_ORIGIN ?? 'http://127.0.0.1:47611';

/**
 * Fills the Content-Security-Policy meta tag in index.html (csp.ts): the strict build policy for
 * `vite build`, the dev policy (with the allowances Vite's dev server needs) only for `vite`
 * serve. The build fails if the placeholder would survive.
 */
function csp(): Plugin {
  let mode: 'build' | 'dev' = 'build';
  let devOrigin = UI_ORIGIN;
  return {
    name: 'aeroforge-csp',
    configResolved(c) {
      mode = c.command === 'serve' ? 'dev' : 'build';
      devOrigin = `http://${typeof c.server.host === 'string' ? c.server.host : '127.0.0.1'}:${c.server.port}`;
    },
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        if (!html.includes(CSP_PLACEHOLDER)) throw new Error('index.html lacks the Content-Security-Policy placeholder');
        return html.replace(CSP_PLACEHOLDER, cspString(mode, mode === 'dev' ? devOrigin : UI_ORIGIN));
      },
    },
  };
}

export default defineConfig({
  plugins: [react(), csp()],
  server: {
    host: '127.0.0.1',
    port: 47611,
    strictPort: true,
    // The UI calls /api on its own origin, so it needs no CORS. Vite's default CORS policy
    // admits every localhost/127.0.0.1 origin, which would let a page on another local port
    // read responses through the proxy; off, preflights reach the API, which grants none.
    cors: false,
    proxy: {
      // HTTP API and the WebSocket event stream both live under /api.
      '/api': { target: API_ORIGIN, changeOrigin: false, ws: true },
      // the service's OpenAPI document, used for capability discovery (e.g. mesh route)
      '/openapi.json': { target: API_ORIGIN, changeOrigin: false },
    },
  },
  preview: { host: '127.0.0.1', port: 47611, strictPort: true, cors: false },
  build: {
    target: 'es2022',
    // Local diagnostics can opt in with npm run build -- --sourcemap.
    sourcemap: false,
    chunkSizeWarningLimit: 1200,
    // Licence texts of every bundled npm package, next to the bundle (verify/web D9).
    license: { fileName: 'THIRD_PARTY_LICENSES.md' },
    // Keep the packages' own legal comments (`@license`, `/*!`) in the minified bundle, and point
    // to the licence file from the top of every chunk.
    rolldownOptions: {
      output: {
        comments: { legal: true, annotation: false, jsdoc: false },
        banner: '/*! AeroForge web UI. Third-party licences: /THIRD_PARTY_LICENSES.md */',
      },
    },
  },
});
