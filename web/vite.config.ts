import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Reserved local ports (ARCHITECTURE.md "Ports and storage"): API 47610, UI 47611.
// The UI binds 127.0.0.1 only and fails instead of silently moving to another port.
const API_ORIGIN = process.env.AEROFORGE_API_ORIGIN ?? 'http://127.0.0.1:47610';

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 47611,
    strictPort: true,
    proxy: {
      // HTTP API and the WebSocket event stream both live under /api.
      '/api': { target: API_ORIGIN, changeOrigin: false, ws: true },
      // the service's OpenAPI document, used for capability discovery (e.g. mesh route)
      '/openapi.json': { target: API_ORIGIN, changeOrigin: false },
    },
  },
  preview: { host: '127.0.0.1', port: 47611, strictPort: true },
  build: { target: 'es2022', sourcemap: true, chunkSizeWarningLimit: 1200 },
});
