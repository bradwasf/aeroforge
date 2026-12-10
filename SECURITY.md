# Security policy

AeroForge is a local-first engineering tool. The API server binds to 127.0.0.1 only; do not
expose it to a network. Every request is checked against a Host allow-list (DNS rebinding) and an
Origin allow-list (CSRF), and bodies must be JSON and at most 10 MiB by default. Every request
requires a per-start bearer token except these, which carry no project data:
- `GET /api/health` and `GET /openapi.json`;
- `POST /api/auth/exchange`, which trades a one-time launch code for the token and requires a UI
  `Origin`;
- with a served UI (`--ui-dir`, or by default the built `web/dist` of a source checkout), `GET`
  of the static UI files outside `/api`.

All of them are still Host-checked. FastAPI's Swagger UI and ReDoc pages (`/docs`, `/redoc`,
`/docs/oauth2-redirect`) are disabled, because they load unpinned scripts from a CDN. The token is
written owner-only to the per-user state directory and never printed, logged or put in a URL. The
web IDE obtains it by exchanging a single-use, five-minute launch code (from the link that
`aeroforge-server` prints to a terminal, or writes to an owner-only file when its output is not a
terminal, or that `aeroforge ui` opens) in a same-origin `POST`. It then keeps the token in
`sessionStorage` (one origin, one tab) and sends it only as a header. AI agents never receive it.
The UI origins are exact loopback origins (`--ui-origin`, no wildcards). The served UI and report
files carry a strict Content-Security-Policy. Details: `docs/api.md` ("Authentication") and
`docs/modules/web.md` ("Token bootstrap").

Known limits:
- Any process running as the same OS user can read the token file, and the start-up link while it
  is live (the terminal, or the owner-only `launch-url-<port>` file).
- Browser extensions with access to the UI origin can read the page and its storage.
- The server never writes a live launch code to a log or pipe, because a log may be readable by
  other users. A terminal session that is itself recorded holds the code for five minutes.
- Dev mode (a separate UI server, such as `npm run dev` on port 47611): the launch link points at
  a port the API does not hold. Whatever process holds the UI port when the link is opened,
  another OS user's included, receives the launch code and can trade it for the token (a port
  squatter). Vite's `--strictPort` makes it exit if the port is taken; open the link only when
  it started. Vite's dev server also relaxes the page's CSP for hot reload and has its own
  security surface.
- For everyday use, serve the built UI from the API's own origin: the server does this by
  default when `web/dist` is built, or with `aeroforge-server --ui-dir web/dist`.

Report vulnerabilities privately via GitHub Security Advisories on this repository rather than in
public issues. Dependency advisories are checked by the local gate `scripts/check.sh` (cargo-deny, pip-audit) and GitHub Dependabot alerts.

Scope note: AeroForge is restricted to civilian and academic aerospace engineering.
