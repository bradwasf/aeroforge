# Privacy: no telemetry

AeroForge collects nothing. The desktop app has no analytics, crash reporting, usage statistics,
identifiers or "phone home" of any kind. The only network traffic the app itself creates is the
update check, and only when the user allows it.

## What the update check sends (measured)

`auto_check` is `ask` on first run: **no request at all** until the user chooses. With checks on
(at most once per 24 h, 30 s after start) or on "Check for updates…":

1. A TLS connection to `github.com` (download: then GitHub's CDN,
   `objects.githubusercontent.com` / `release-assets.githubusercontent.com`). Like any connection,
   it reveals the IP address and the TLS client hello.
2. `GET /bradwasf/aeroforge/releases/latest/download/latest.json` (beta channel: also
   `…/releases/download/channel-beta/latest.json`), with exactly these headers, recorded by the
   lifecycle test's server (scenario L10b):

   ```
   accept: application/json
   user-agent: tauri-plugin-updater/2.14.1
   host: <server>
   ```

   No app version, OS, architecture, user, machine or installation identifier, no cookies, no
   query string. (The User-Agent names the updater library version, which is the same for every
   copy of a given AeroForge release.)
3. Only if an update is found and the user installs it: `GET <artifact URL>` with the same
   User-Agent and `accept: application/octet-stream`.

With auto-check off, L10a measured zero requests during start-up and idle. When GitHub cannot be
reached the check fails silently (L10c); nothing else in the app uses the network.

## The Python service

The bundled service listens on 127.0.0.1 only. Two of its dependencies (FastAPI 0.166 and the MCP
SDK) depend on `opentelemetry-api`, which is a no-op API without an SDK and exporter. FastAPI would
only export traces with `FASTAPI_OTEL_AUTO_CONFIGURE=true`, an OTLP endpoint *and*
`opentelemetry-sdk` plus an exporter installed; none of these is in `uv.lock` or the runtime. The
desktop shell also removes every `OTEL_*` and `FASTAPI_OTEL*` variable from the service's
environment and sets `OTEL_SDK_DISABLED=true`.

## The guard

`scripts/check_no_telemetry.py` runs in the gate (`scripts/check.sh`) and in the release workflow:
- fails on analytics, crash-reporting or telemetry packages in the Cargo, Python and npm locks
  (deny-list: Sentry, PostHog, Segment, Mixpanel, Amplitude, Bugsnag, Datadog, Aptabase, OpenTelemetry
  SDKs/exporters, …); `opentelemetry-api` is allowed only while no SDK or exporter is present;
- fails on URL template variables in updater endpoints (`{{current_version}}`, `{{target}}`,
  `{{arch}}`, …);
- allows outbound URLs in the desktop Rust code only under
  `https://github.com/bradwasf/aeroforge/releases`;
- fails on beacons or external fetches in the web IDE sources.

Tests: `tests/test_no_telemetry.py` (the guard catches fixtures with each kind of violation), the
Rust endpoint tests (no templates, no query strings), and lifecycle L10.

## What the maintainer can see

Only GitHub's aggregate download count per release asset (`process.md`, "Download counts").
