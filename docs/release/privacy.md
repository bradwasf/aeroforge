# Privacy: no telemetry

AeroForge collects nothing. The desktop app has no analytics, crash reporting, usage statistics,
identifiers or "phone home" of any kind. The only network traffic the app itself creates is the
update check, and only when the user allows it. Two other features can use the network, each only
when the user acts: the AI assistant, when the user sends a chat message, and the component
manager, when the user asks it for a component (below).

## Online setup

The separate online installer asks before contacting GitHub. It requests the selected
version and platform's full installer from the project's release, following HTTPS redirects
only to the hosts allowed for updates. The file name reveals the selected version, architecture
and package format. Setup sends no installation identifier. Direct full downloads remain
available for offline installation.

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

## The AI assistant (only when the user sends a message)

The assistant panel (`docs/design/ai-agents.md`) drives an agent CLI the user installed
and signed into themselves (Claude Code, Codex, OpenCode, Antigravity, …) or a custom
OpenAI-compatible endpoint the user configured. Nothing is probed when the service starts.
Opening the panel runs, locally, each CLI's `--version` and its own sign-in status command;
nothing reaches the network until the user sends a chat message. Then the chosen agent (with
its own credentials) or the custom endpoint (with the API key read from the environment
variable the user names in `api_key_env`, never stored in the config) receives that message,
the conversation so far and the results of the AeroForge tools the agent calls (project data
the user can already read). AeroForge ships no endpoint, key or account; what the provider does
with the data is governed by the user's agreement with it.

## Component downloads (only when the user asks)

`aeroforge-components` (T23, `docs/modules/components.md`) downloads the component index and
the components the user installs or updates from the project's own GitHub Releases
(`https://github.com/bradwasf/aeroforge/releases/download/…`), over HTTPS with a size
cap, and checks each signature and SHA-256. It runs only when the user runs it: the service
does not expose it over its API and nothing starts it on its own. Air-gapped machines use
offline bundles.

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

`scripts/check_no_telemetry.py` runs in the gate (`scripts/check.sh`), which every release runs (`scripts/release.sh`):
- fails on analytics, crash-reporting or telemetry packages in the Cargo, Python and npm locks
  (deny-list: Sentry, PostHog, Segment, Mixpanel, Amplitude, Bugsnag, Datadog, Aptabase, OpenTelemetry
  SDKs/exporters, …); `opentelemetry-api` is allowed only while no SDK or exporter is present;
- fails on URL template variables in updater endpoints (`{{current_version}}`, `{{target}}`,
  `{{arch}}`, …);
- allows outbound URLs in the desktop Rust code (all of it outside `#[cfg(test)]` modules,
  `build.rs` included) only under `https://github.com/bradwasf/aeroforge/releases`;
- allows URLs in the Python service's string literals (docstrings and `homepage=` provenance
  metadata excepted) only for loopback, the two JSON Schema identifiers, which are never fetched,
  and the project's own GitHub Releases (component downloads; an f-string built from
  module-level string names is checked as the URL it builds);
- fails on beacons or external fetches in the web IDE sources.

A text scan cannot see a URL assembled at run time; the measured request capture (lifecycle
L10, `tests/verify_desktop_live.py`) covers that.

Tests: `tests/test_no_telemetry.py` and `tests/verify_desktop_telemetry.py` (the guard catches
fixtures with each kind of violation), the Rust endpoint tests (no templates, no query strings),
and lifecycle L10.

## What the maintainer can see

Only GitHub's aggregate download count per release asset (`process.md`, "Download counts").
