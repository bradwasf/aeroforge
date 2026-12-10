# Privacy: no telemetry

AeroForge collects nothing. The desktop app has no analytics, crash reporting, usage statistics,
identifiers or "phone home" of any kind. The only network traffic the app itself creates is the
update check, and only when the user allows it. The one other feature that can use the network
is the optional AI assistant, which is off until the user configures it (below).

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
reached the check fails silently (L10c).

The manifest is read by the shell itself (not by the updater plugin) so that its size can be
capped at 1 MiB; the request is the same, User-Agent included (a unit test keeps that string equal
to the locked plugin version). Update downloads larger than 1 GiB are abandoned.

## The optional AI assistant (off by default)

The assistant panel stays disabled until the user adds an `"assistant"` section with `enabled`,
`base_url` and `model` to `<home>/config.json` (`python/aeroforge/ai/config.py`). Then, and only
when the user sends a message, the Python service sends that message, the conversation so far
and the results of the tools the model asks for (project data the user can already read) to
**the endpoint the user configured**: a local model server or a cloud provider of their choice,
with the API key read from the environment variable the user names in `api_key_env` (never
stored in the config). AeroForge ships no default endpoint, no key and no provider; nothing is
sent anywhere else, and nothing is sent while the panel is unused. What that provider does with
the data is governed by the user's agreement with it.

## The Python service

The bundled service listens on 127.0.0.1 only. Two of its dependencies (FastAPI 0.166 and the MCP
SDK) depend on `opentelemetry-api`, which is a no-op API without an SDK and exporter. FastAPI would
only export traces with `FASTAPI_OTEL_AUTO_CONFIGURE=true`, an OTLP endpoint *and*
`opentelemetry-sdk` plus an exporter installed; none of these is in `uv.lock` or the runtime. The
desktop shell starts the service with an allow-listed environment (`service.rs`
`sidecar_env`): system essentials (`PATH`, `HOME`, locale, temp dirs, Windows system variables),
the user's TLS and proxy settings, `AEROFORGE_*`, names ending in `_API_KEY` and the assistant's
`api_key_env`. Every `PYTHON*`, `OTEL_*`, `FASTAPI_OTEL*`, `DYLD_*` and `LD_*` variable is
dropped whatever its name matches, and `OTEL_SDK_DISABLED=true` is set. Solver processes the
service starts inherit exactly this environment.

## The guard

`scripts/check_no_telemetry.py` runs in the gate (`scripts/check.sh`) and in the release workflow:
- fails on analytics, crash-reporting or telemetry packages in the Cargo, Python and npm locks
  (deny-list: Sentry, PostHog, Segment, Mixpanel, Amplitude, Bugsnag, Datadog, Aptabase, OpenTelemetry
  SDKs/exporters, …); `opentelemetry-api` is allowed only while no SDK or exporter is present;
- fails on URL template variables in updater endpoints (`{{current_version}}`, `{{target}}`,
  `{{arch}}`, …);
- allows outbound URLs in the desktop Rust code (all of it outside `#[cfg(test)]` modules,
  `build.rs` included) only under `https://github.com/bradwasf/aeroforge/releases`;
- allows URLs in the Python service's string literals (docstrings excepted) only for loopback
  and the two JSON Schema identifiers, which are never fetched;
- fails on beacons or external fetches in the web IDE sources.

A text scan cannot see a URL assembled at run time; the measured request capture (lifecycle
L10, `tests/verify_desktop_live.py`) covers that.

Tests: `tests/test_no_telemetry.py` and `tests/verify_desktop_telemetry.py` (the guard catches
fixtures with each kind of violation), the Rust endpoint tests (no templates, no query strings),
and lifecycle L10.

## What the maintainer can see

Only GitHub's aggregate download count per release asset (`process.md`, "Download counts").
