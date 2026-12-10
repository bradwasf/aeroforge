# Security policy

AeroForge is a local-first engineering tool. The API server binds to 127.0.0.1 only; do not
expose it to a network. Every request is checked against a Host allow-list (DNS rebinding) and an
Origin allow-list (CSRF), and bodies must be JSON and at most 10 MiB by default. Every request
requires a per-start bearer token except these, which carry no project data:
- `GET /api/health` and `GET /openapi.json`;
- `POST /api/auth/exchange`, which trades a one-time launch code for the token and requires a UI
  `Origin`;
- with `--ui-dir`, `GET` of the static UI files outside `/api`.

All of them are still Host-checked. FastAPI's Swagger UI and ReDoc pages (`/docs`, `/redoc`,
`/docs/oauth2-redirect`) are disabled, because they load unpinned scripts from a CDN. The token is
written owner-only to the per-user state directory and never printed, logged or put in a URL. The
web IDE obtains it by exchanging a single-use, five-minute launch code (from the link that
`aeroforge-server` prints or `aeroforge ui` opens) in a same-origin `POST`. It then keeps the token in
`sessionStorage` (one origin, one tab) and sends it only as a header. AI agents never receive it.
The UI origins are exact loopback origins (`--ui-origin`, no wildcards). The served UI and report
files carry a strict Content-Security-Policy. Details: `docs/api.md` ("Authentication") and
`docs/modules/web.md` ("Token bootstrap").

Known limits: any process running as the same OS user can read the token file. Browser extensions
with access to the UI origin can read the page and its storage. Vite's dev server (`npm run dev`) is
a development tool: it relaxes the page's CSP for hot reload and has its own security surface.
For everyday use, serve the built UI with `aeroforge-server --ui-dir web/dist`.

Report vulnerabilities privately via GitHub Security Advisories on this repository rather than in
public issues. Dependency advisories are checked by the local gate `scripts/check.sh` (cargo-deny, pip-audit) and GitHub Dependabot alerts.

Scope note: AeroForge is restricted to civilian and academic aerospace engineering.
