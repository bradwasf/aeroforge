//! Update state machine around tauri-plugin-updater (docs/design/desktop-updater.md §3).
//!
//! check (channel manifests, strict "newer than", policy-checked URLs) → download (progress,
//! minisign + signed-version verification inside the plugin) → install request → activity gate:
//! idle and confirmed → stop the service → install → restart; busy, dirty or unknown → deferred,
//! polled every 30 s, and when idle the user is asked again. Nothing installs without
//! `service::may_install(gate, confirmed)`.
//!
//! The manifest is fetched here, not by the plugin, so its size is capped
//! ([`MAX_MANIFEST_BYTES`]); the plugin then builds the update from it with
//! `restore_update`, which applies the same target selection and version comparator and
//! always requires the signature to bind the announced version. The stable channel never
//! offers a pre-release ([`offered`]).

use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, Runtime};
use tauri_plugin_updater::{Update, UpdaterExt};

use crate::endpoints;
use crate::service::{self, Gate};
use crate::settings::Channel;

/// Embedded at build time by build.rs (see `pubkey.rs`).
pub const PUBKEY: &str = env!("AEROFORGE_UPDATER_PUBKEY");
pub const KEY_KIND: &str = env!("AEROFORGE_UPDATER_KEY_KIND");
pub const TEST_BUILD: bool = cfg!(feature = "throwaway-test-key");

pub const CHECK_TIMEOUT: Duration = Duration::from_secs(15);
pub const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
pub const DEFER_POLL: Duration = Duration::from_secs(30);
pub const MAX_REDIRECTS: usize = 5;
/// A real manifest is about 2 KiB; anything over 1 MiB is refused unread.
pub const MAX_MANIFEST_BYTES: usize = 1 << 20;
/// Update artifacts are buffered in memory; the measured macOS one is 165 MiB
/// (docs/release/sizes.md). A download growing past 1 GiB is abandoned.
pub const MAX_ARTIFACT_BYTES: u64 = 1 << 30;
const _: () = assert!(MAX_ARTIFACT_BYTES >= 4 * 173_184_540 && MAX_MANIFEST_BYTES >= 64 * 1024);
/// The exact User-Agent the plugin itself sends (docs/release/privacy.md lists it); a unit
/// test keeps it equal to the locked plugin version.
pub const MANIFEST_USER_AGENT: &str = "tauri-plugin-updater/2.14.1";

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "phase", rename_all = "snake_case")]
pub enum Phase {
    /// The updater cannot run in this build (no or invalid key).
    Disabled {
        reason: String,
    },
    Idle,
    Checking,
    UpToDate,
    Available {
        version: String,
        notes: Option<String>,
        date: Option<String>,
    },
    Downloading {
        version: String,
        received: u64,
        total: Option<u64>,
    },
    /// Downloaded and verified (signature + signed version); waiting for "Install".
    Ready {
        version: String,
    },
    /// Install requested while work would be interrupted; polled until idle.
    Deferred {
        version: String,
        reason: String,
    },
    /// Idle now: the user must confirm again before anything is installed.
    AwaitingConfirmation {
        version: String,
    },
    Installing {
        version: String,
    },
    Error {
        message: String,
    },
}

struct Inner {
    phase: Phase,
    update: Option<Update>,
    bytes: Option<Vec<u8>>,
    deferral: Option<tauri::async_runtime::JoinHandle<()>>,
    last_check_ok: Option<u64>,
}

/// Shared updater state (managed by Tauri).
pub struct Updates {
    inner: Mutex<Inner>,
}

/// What the shell must provide to the updater.
pub trait Host: Send + Sync + 'static {
    fn channel(&self) -> Channel;
    fn token(&self) -> Option<String>;
    /// The loopback port the service runs on (the preferred port or the fallback).
    fn port(&self) -> u16;
    fn record_successful_check(&self, unix: u64);
    /// Stop the service before the app files are replaced.
    fn stop_service(&self);
    /// Start the service again (after a failed install, P-2).
    fn restart_service<R: Runtime>(this: Arc<Self>, app: &AppHandle<R>)
    where
        Self: Sized;
}

impl Updates {
    pub fn new() -> Self {
        let phase = match crate::pubkey::validate(PUBKEY) {
            Ok(k) if (k.kind == crate::pubkey::KeyKind::Test) == TEST_BUILD => Phase::Idle,
            Ok(_) => Phase::Disabled {
                reason: "key kind does not match the build kind".into(),
            },
            Err(e) => Phase::Disabled {
                reason: format!(
                    "{e}. This build cannot verify updates, so updating is disabled; install new \
                     versions manually from the Releases page."
                ),
            },
        };
        Self {
            inner: Mutex::new(Inner {
                phase,
                update: None,
                bytes: None,
                deferral: None,
                last_check_ok: None,
            }),
        }
    }

    pub fn phase(&self) -> Phase {
        self.inner.lock().unwrap().phase.clone()
    }

    pub fn disabled(&self) -> bool {
        matches!(self.phase(), Phase::Disabled { .. })
    }

    fn set<R: Runtime>(&self, app: &AppHandle<R>, phase: Phase) {
        self.inner.lock().unwrap().phase = phase.clone();
        crate::automation::log("phase", serde_json::to_value(&phase).unwrap_or_default());
        let _ = app.emit_to("updates", "updates://phase", phase);
    }
}

impl Default for Updates {
    fn default() -> Self {
        Self::new()
    }
}

/// Redirects must stay on https and on an allowed host (GitHub sends downloads to its CDN
/// with signed query strings, which is why only the scheme and host are checked here).
fn redirect_policy() -> reqwest::redirect::Policy {
    reqwest::redirect::Policy::custom(|attempt| {
        if attempt.previous().len() >= MAX_REDIRECTS {
            attempt.error("too many redirects")
        } else if !endpoints::redirect_allowed(attempt.url()) {
            attempt.error("redirect leaves the update policy (https, allowed hosts)")
        } else {
            attempt.follow()
        }
    })
}

fn configure(b: reqwest::ClientBuilder) -> reqwest::ClientBuilder {
    #[allow(unused_mut)]
    let mut b = b.redirect(redirect_policy()).https_only(true);
    #[cfg(feature = "throwaway-test-key")]
    {
        // TEST BUILDS ONLY: trust a throwaway CA for the local HTTPS test server. The system
        // trust store is never modified; release builds do not contain this code.
        if let Ok(path) = std::env::var("AEROFORGE_TEST_EXTRA_CA")
            && let Ok(pem) = std::fs::read(&path)
            && let Ok(cert) = reqwest::Certificate::from_pem(&pem)
        {
            b = b.tls_certs_merge([cert]);
        }
    }
    b
}

/// Whether `remote` is offered to a build at `current`: strictly newer (never a downgrade or
/// a reinstall), and a pre-release only on the beta channel.
pub fn offered(current: &semver::Version, remote: &semver::Version, channel: Channel) -> bool {
    // SemVer precedence ignores build metadata: `0.1.0+1` is not newer than `0.1.0`
    remote.cmp_precedence(current).is_gt() && (channel == Channel::Beta || remote.pre.is_empty())
}

/// Whether a download that has `received` bytes and announces `total` exceeds
/// [`MAX_ARTIFACT_BYTES`]: it is then abandoned.
fn over_artifact_cap(received: u64, total: Option<u64>) -> bool {
    received > MAX_ARTIFACT_BYTES || total.is_some_and(|t| t > MAX_ARTIFACT_BYTES)
}

/// Read a response body, refusing it as soon as it exceeds `max` bytes.
async fn read_capped(mut res: reqwest::Response, max: usize) -> Result<Vec<u8>, String> {
    if res.content_length().is_some_and(|n| n > max as u64) {
        return Err(format!("the update manifest is larger than {max} bytes"));
    }
    let mut body = Vec::new();
    while let Some(chunk) = res.chunk().await.map_err(|e| e.to_string())? {
        if body.len() + chunk.len() > max {
            return Err(format!("the update manifest is larger than {max} bytes"));
        }
        body.extend_from_slice(&chunk);
    }
    Ok(body)
}

/// HTTPS client for manifests and online setup. Callers validate the initial URL
/// with [`endpoints::check`]. The timeout covers the entire request, including the body.
/// reqwest is built without a TLS crypto provider (the plugin's `rustls-tls` feature),
/// and building a client without one panics, so install the
/// same provider the plugin installs (ring) first, as the plugin does.
pub fn manifest_client(timeout: Duration) -> Result<reqwest::Client, String> {
    if rustls::crypto::CryptoProvider::get_default().is_none() {
        // The provider is process-wide and the plugin installs this same one for the download,
        // so both requests use identical TLS. rustls 0.23.48 deprecates it only for lacking
        // post-quantum key exchange; switching (aws-lc-rs) belongs with the plugin's own switch.
        // `install_default` fails only if another thread installed one first: just as good.
        #[allow(deprecated)]
        let _ = rustls::crypto::ring::default_provider().install_default();
    }
    configure(reqwest::Client::builder())
        .user_agent(MANIFEST_USER_AGENT)
        .timeout(timeout)
        .build()
        .map_err(|e| e.to_string())
}

/// GET a manifest under the update policy (https only, policy-checked redirects, timeout)
/// with the plugin's own headers; `None` for 204 No Content.
async fn fetch_manifest(url: &str, timeout: Duration) -> Result<Option<serde_json::Value>, String> {
    let client = manifest_client(timeout)?;
    let res = client
        .get(url)
        .header(reqwest::header::ACCEPT, "application/json")
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if res.status() == reqwest::StatusCode::NO_CONTENT {
        return Ok(None);
    }
    if !res.status().is_success() {
        return Err(format!("update endpoint returned {}", res.status()));
    }
    let body = read_capped(res, MAX_MANIFEST_BYTES).await?;
    serde_json::from_slice(&body)
        .map(Some)
        .map_err(|e| format!("the update manifest is not JSON: {e}"))
}

async fn check_one<R: Runtime>(
    app: &AppHandle<R>,
    url: &str,
    timeout: Duration,
    channel: Channel,
) -> Result<Option<Update>, String> {
    let u = endpoints::check(url).map_err(|e| e.to_string())?;
    let updater = app
        .updater_builder()
        .endpoints(vec![u.clone()])
        .map_err(|e| e.to_string())?
        .timeout(timeout)
        .configure_client(configure)
        .version_comparator(move |current, remote| offered(&current, &remote.version, channel))
        .build()
        .map_err(|e| e.to_string())?;
    let Some(raw) = fetch_manifest(u.as_str(), timeout).await? else {
        return Ok(None);
    };
    // same target selection and comparator as check(), signed version always required
    updater.restore_update(raw).map_err(|e| e.to_string())
}

/// Check the channel's manifests; for beta take the highest version offered.
pub async fn check<R: Runtime, H: Host>(
    app: &AppHandle<R>,
    host: &Arc<H>,
) -> Result<Option<String>, String> {
    let st = app.state::<Updates>();
    if st.disabled() {
        return Err("updates are disabled in this build".into());
    }
    {
        let i = st.inner.lock().unwrap();
        if matches!(
            i.phase,
            Phase::Downloading { .. } | Phase::Installing { .. }
        ) {
            return Err("busy".into());
        }
    }
    st.set(app, Phase::Checking);
    let mut best: Option<Update> = None;
    let mut errors = Vec::new();
    let mut any_ok = false;
    let channel = host.channel();
    for url in endpoints::manifests(channel) {
        match check_one(app, &url, CHECK_TIMEOUT, channel).await {
            Ok(found) => {
                any_ok = true;
                if let Some(u) = found {
                    let newer = match &best {
                        None => true,
                        Some(b) => semver_gt(&u.version, &b.version),
                    };
                    if newer {
                        best = Some(u);
                    }
                }
            }
            Err(e) => errors.push(e),
        }
    }
    if !any_ok {
        let msg = format!("update check failed: {}", errors.join("; "));
        st.set(
            app,
            Phase::Error {
                message: msg.clone(),
            },
        );
        return Err(msg);
    }
    let now = crate::settings::now_unix();
    host.record_successful_check(now);
    st.inner.lock().unwrap().last_check_ok = Some(now);
    match best {
        None => {
            st.set(app, Phase::UpToDate);
            Ok(None)
        }
        Some(u) => {
            let v = u.version.clone();
            let phase = Phase::Available {
                version: v.clone(),
                notes: u.body.clone(),
                date: u.date.map(|d| d.to_string()),
            };
            {
                let mut i = st.inner.lock().unwrap();
                i.update = Some(u);
                i.bytes = None;
            }
            st.set(app, phase);
            Ok(Some(v))
        }
    }
}

fn semver_gt(a: &str, b: &str) -> bool {
    match (semver::Version::parse(a), semver::Version::parse(b)) {
        (Ok(a), Ok(b)) => a.cmp_precedence(&b).is_gt(),
        _ => false,
    }
}

/// Download (and verify) the available update, reporting progress.
pub async fn download<R: Runtime>(app: &AppHandle<R>) -> Result<(), String> {
    let st = app.state::<Updates>();
    let update = {
        let i = st.inner.lock().unwrap();
        match (&i.phase, &i.update) {
            (Phase::Available { .. } | Phase::Error { .. }, Some(u)) => u.clone(),
            _ => return Err("no update to download".into()),
        }
    };
    let mut update = update;
    // the check timeout would otherwise also bound the whole download
    update.timeout = Some(DOWNLOAD_TIMEOUT);
    // the plugin only warns about a non-https download URL; AeroForge refuses it
    endpoints::check(update.download_url.as_str()).map_err(|e| {
        let m = format!("refusing the download URL: {e}");
        st.set(app, Phase::Error { message: m.clone() });
        m
    })?;
    let version = update.version.clone();
    st.set(
        app,
        Phase::Downloading {
            version: version.clone(),
            received: 0,
            total: None,
        },
    );
    let app2 = app.clone();
    let v2 = version.clone();
    let mut received: u64 = 0;
    let mut last_emit = 0u64;
    let too_big = Arc::new(tokio::sync::Notify::new());
    let too_big2 = too_big.clone();
    let download = update.download(
        move |chunk, total| {
            received += chunk as u64;
            if over_artifact_cap(received, total) {
                too_big2.notify_one();
            }
            if received - last_emit >= 256 * 1024 || Some(received) == total {
                last_emit = received;
                let s = app2.state::<Updates>();
                s.set(
                    &app2,
                    Phase::Downloading {
                        version: v2.clone(),
                        received,
                        total,
                    },
                );
            }
        },
        || {},
    );
    // dropping the download future stops it; nothing of it is kept
    let result = tokio::select! {
        r = download => r.map_err(|e| e.to_string()),
        _ = too_big.notified() => Err(format!("the update is larger than {MAX_ARTIFACT_BYTES} bytes")),
    };
    match result {
        Ok(bytes) => {
            {
                let mut i = st.inner.lock().unwrap();
                i.bytes = Some(bytes);
            }
            st.set(app, Phase::Ready { version });
            Ok(())
        }
        Err(e) => {
            // includes signature and signed-version failures: nothing is kept
            let m = format!("download or verification failed: {e}");
            st.inner.lock().unwrap().bytes = None;
            st.set(app, Phase::Error { message: m.clone() });
            Err(m)
        }
    }
}

/// The user pressed "Install": install now if nothing would be interrupted, else defer.
pub async fn request_install<R: Runtime, H: Host>(
    app: &AppHandle<R>,
    host: &Arc<H>,
) -> Result<String, String> {
    let st = app.state::<Updates>();
    let version = match st.phase() {
        Phase::Ready { version } | Phase::Deferred { version, .. } => version,
        _ => return Err("no downloaded update".into()),
    };
    let gate = service::gate(host.port(), host.token().as_deref()).await;
    crate::automation::log("gate", serde_json::to_value(&gate).unwrap_or_default());
    // the button press is the confirmation for an install that interrupts nothing
    if service::may_install(&gate, true) {
        return install(app, host, &version).await.map(String::from);
    }
    defer(app, host, version, &gate);
    Ok("deferred".into())
}

fn defer<R: Runtime, H: Host>(app: &AppHandle<R>, host: &Arc<H>, version: String, gate: &Gate) {
    let st = app.state::<Updates>();
    st.set(
        app,
        Phase::Deferred {
            version: version.clone(),
            reason: gate.describe(),
        },
    );
    let app2 = app.clone();
    let host2 = host.clone();
    let poll = automation_poll().unwrap_or(DEFER_POLL);
    let handle = tauri::async_runtime::spawn(async move {
        loop {
            tokio::time::sleep(poll).await;
            let g = service::gate(host2.port(), host2.token().as_deref()).await;
            crate::automation::log("gate", serde_json::to_value(&g).unwrap_or_default());
            let s = app2.state::<Updates>();
            if !matches!(s.phase(), Phase::Deferred { .. }) {
                return;
            }
            if g.is_idle() {
                // never install here: ask the user again
                s.set(
                    &app2,
                    Phase::AwaitingConfirmation {
                        version: version.clone(),
                    },
                );
                crate::show_updates_window(&app2, false);
                return;
            }
            s.set(
                &app2,
                Phase::Deferred {
                    version: version.clone(),
                    reason: g.describe(),
                },
            );
        }
    });
    if let Some(old) = st.inner.lock().unwrap().deferral.replace(handle) {
        old.abort();
    }
}

fn automation_poll() -> Option<Duration> {
    #[cfg(feature = "throwaway-test-key")]
    if let Ok(ms) = std::env::var("AEROFORGE_TEST_DEFER_POLL_MS") {
        return ms.parse().ok().map(Duration::from_millis);
    }
    None
}

/// The user confirmed after a deferral: check once more, then install or defer again.
pub async fn confirm_install<R: Runtime, H: Host>(
    app: &AppHandle<R>,
    host: &Arc<H>,
) -> Result<String, String> {
    let st = app.state::<Updates>();
    let Phase::AwaitingConfirmation { version } = st.phase() else {
        return Err("nothing is waiting for confirmation".into());
    };
    let gate = service::gate(host.port(), host.token().as_deref()).await;
    if service::may_install(&gate, true) {
        install(app, host, &version).await.map(String::from)
    } else {
        defer(app, host, version, &gate);
        Ok("deferred".into())
    }
}

/// Cancel a deferral or a pending confirmation (the download is kept).
pub fn cancel_install<R: Runtime>(app: &AppHandle<R>) {
    let st = app.state::<Updates>();
    let version = match st.phase() {
        Phase::Deferred { version, .. } | Phase::AwaitingConfirmation { version } => version,
        _ => return,
    };
    if let Some(h) = st.inner.lock().unwrap().deferral.take() {
        h.abort();
    }
    st.set(app, Phase::Ready { version });
}

/// Install after the gate said idle: drain, check again, stop the service, install.
/// Returns "installing" (the app restarts) or "deferred" (work appeared meanwhile).
async fn install<R: Runtime, H: Host>(
    app: &AppHandle<R>,
    host: &Arc<H>,
    version: &str,
) -> Result<&'static str, String> {
    let st = app.state::<Updates>();
    let (update, bytes) = {
        let i = st.inner.lock().unwrap();
        match (&i.update, &i.bytes) {
            (Some(u), Some(b)) => (u.clone(), b.clone()),
            _ => return Err("the downloaded update is missing".into()),
        }
    };
    // P-1: the service refuses new runs from here on, and its answer is checked again, so a
    // run started after the first check defers the install instead of being stopped.
    let token = host.token();
    let drained = service::drain(host.port(), token.as_deref(), true).await;
    crate::automation::log("drain", serde_json::to_value(&drained).unwrap_or_default());
    if !service::may_install(&drained, true) {
        let _ = service::drain(host.port(), token.as_deref(), false).await;
        defer(app, host, version.to_string(), &drained);
        return Ok("deferred");
    }
    st.set(
        app,
        Phase::Installing {
            version: version.into(),
        },
    );
    host.stop_service();
    // Update::install verifies the bytes again before writing anything
    let res = tauri::async_runtime::spawn_blocking(move || update.install(bytes))
        .await
        .map_err(|e| e.to_string())
        .and_then(|r| r.map_err(|e| e.to_string()));
    match res {
        Ok(()) => {
            crate::automation::log("installed", serde_json::json!({"version": version}));
            crate::instance::stop_answering(); // the restarted app takes over (instance.rs)
            app.restart();
        }
        Err(e) => {
            // P-2: the service was stopped for an install that did not happen: start it
            // again, and say only what can be seen on disk.
            let intact = std::env::current_exe().is_ok_and(|p| p.is_file());
            let m = install_failed_message(&e, intact);
            crate::automation::log(
                "install_failed",
                serde_json::json!({"error": e, "app_intact": intact}),
            );
            st.set(app, Phase::Error { message: m.clone() });
            if intact {
                H::restart_service(host.clone(), app);
            }
            Err(m)
        }
    }
}

/// The Updates window's message after a failed install (P-2).
pub fn install_failed_message(error: &str, app_intact: bool) -> String {
    if app_intact {
        format!(
            "Installation failed: {error}. The update was not installed; this version of \
             AeroForge is still in place and its service is starting again."
        )
    } else {
        format!(
            "Installation failed: {error}. The installed app may be incomplete: quit AeroForge \
             and install it again from the Releases page. Your projects and settings are not \
             affected (they are not stored in the app)."
        )
    }
}

/// Last successful check in this session (Unix seconds).
pub fn last_check_ok<R: Runtime>(app: &AppHandle<R>) -> Option<u64> {
    app.state::<Updates>().inner.lock().unwrap().last_check_ok
}

#[cfg(test)]
mod tests {
    use super::*;

    /// In the gate (no live test needed): the caps' values, and the artifact cap's
    /// boundary.
    #[test]
    fn the_size_caps_are_one_mib_and_one_gib_and_hold_at_the_boundary() {
        assert_eq!(MAX_MANIFEST_BYTES, 1 << 20);
        assert_eq!(MAX_ARTIFACT_BYTES, 1 << 30);
        assert!(!over_artifact_cap(MAX_ARTIFACT_BYTES, None));
        assert!(!over_artifact_cap(0, Some(MAX_ARTIFACT_BYTES)));
        assert!(over_artifact_cap(MAX_ARTIFACT_BYTES + 1, None));
        assert!(over_artifact_cap(0, Some(MAX_ARTIFACT_BYTES + 1)));
        assert!(over_artifact_cap(MAX_ARTIFACT_BYTES + 1, Some(10))); // a lying Content-Length
    }

    /// Serve one canned HTTP/1.1 response on a loopback port; returns its URL.
    async fn serve_once(head: String, body: Vec<u8>) -> String {
        use tokio::io::{AsyncReadExt as _, AsyncWriteExt as _};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move {
            let (mut sock, _) = listener.accept().await.unwrap();
            let mut buf = [0u8; 4096];
            let _ = sock.read(&mut buf).await;
            let _ = sock.write_all(head.as_bytes()).await;
            let _ = sock.write_all(&body).await;
            let _ = sock.shutdown().await;
        });
        format!("http://{addr}/latest.json")
    }

    fn chunked(body: &[u8]) -> Vec<u8> {
        let mut out = Vec::new();
        for c in body.chunks(100) {
            out.extend_from_slice(format!("{:x}\r\n", c.len()).as_bytes());
            out.extend_from_slice(c);
            out.extend_from_slice(b"\r\n");
        }
        out.extend_from_slice(b"0\r\n\r\n");
        out
    }

    async fn read_from(head: &str, body: Vec<u8>, max: usize) -> Result<Vec<u8>, String> {
        let url = serve_once(head.to_string(), body).await;
        // plain http on loopback (the policy client is https-only). Its own TLS config with an
        // explicit provider: installing the process-wide default here would hide a missing
        // install in manifest_client() from the_manifest_client_builds_with_a_tls_provider.
        // rustls deprecates ring only for lacking post-quantum key exchange (manifest_client)
        #[allow(deprecated)]
        let tls = rustls::ClientConfig::builder_with_provider(std::sync::Arc::new(
            rustls::crypto::ring::default_provider(),
        ))
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_root_certificates(rustls::RootCertStore::empty())
        .with_no_client_auth();
        let client = reqwest::Client::builder()
            .tls_backend_preconfigured(tls)
            .build()
            .unwrap();
        let res = client.get(url).send().await.unwrap();
        read_capped(res, max).await
    }

    /// In the gate: the manifest reader refuses a body over the cap whether or not it
    /// announces its length, and accepts one exactly at the cap.
    #[tokio::test]
    async fn the_manifest_reader_refuses_a_body_over_the_cap() {
        let max = 1000;
        let ok = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n";
        // announced too large: refused before the body is read
        let announced = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n", max + 1);
        let e = read_from(&announced, vec![b'x'; max + 1], max)
            .await
            .unwrap_err();
        assert!(e.contains("larger than 1000 bytes"), "{e}");
        // no length announced (chunked): refused once the stream passes the cap
        let e = read_from(ok, chunked(&vec![b'x'; max + 1]), max)
            .await
            .unwrap_err();
        assert!(e.contains("larger than 1000 bytes"), "{e}");
        // exactly at the cap: accepted
        let body = read_from(ok, chunked(&vec![b'x'; max]), max).await.unwrap();
        assert_eq!(body.len(), max);
    }

    #[test]
    fn the_manifest_client_builds_with_a_tls_provider() {
        // building a reqwest client without a provider panics
        let c = std::thread::spawn(|| manifest_client(Duration::from_secs(1)).map(|_| ()))
            .join()
            .expect("building the manifest client panicked");
        assert_eq!(c, Ok(()));
        assert!(rustls::crypto::CryptoProvider::get_default().is_some());
    }

    fn v(s: &str) -> semver::Version {
        semver::Version::parse(s).unwrap()
    }

    #[test]
    fn stable_never_offers_a_prerelease_and_nothing_offers_a_downgrade() {
        let cur = v("0.1.0");
        assert!(offered(&cur, &v("0.1.1"), Channel::Stable));
        assert!(!offered(&cur, &v("0.2.0-beta.1"), Channel::Stable));
        assert!(offered(&cur, &v("0.2.0-beta.1"), Channel::Beta));
        assert!(offered(&cur, &v("0.2.0"), Channel::Beta));
        for ch in [Channel::Stable, Channel::Beta] {
            assert!(!offered(&cur, &v("0.1.0"), ch), "no reinstall");
            assert!(!offered(&cur, &v("0.0.9"), ch), "no downgrade");
            assert!(
                !offered(&cur, &v("0.1.0-rc.1"), ch),
                "a pre-release of the current one is older"
            );
        }
        assert!(
            !offered(&cur, &v("0.1.0+1"), Channel::Beta),
            "build metadata is not newer"
        );
        // a beta user on a pre-release moves to the final release on either channel
        assert!(offered(&v("0.2.0-beta.1"), &v("0.2.0"), Channel::Stable));
    }

    #[test]
    fn failed_install_message_says_only_what_is_known() {
        let ok = install_failed_message("disk full", true);
        assert!(ok.contains("disk full") && ok.contains("starting again"));
        let bad = install_failed_message("rename failed", false);
        assert!(bad.contains("may be incomplete") && !bad.contains("starting again"));
        assert!(!ok.contains("was not changed"), "P-2: no unverified claim");
    }

    #[test]
    fn manifest_user_agent_is_the_locked_plugin_version() {
        let lock = include_str!("../Cargo.lock");
        let at = lock
            .find("name = \"tauri-plugin-updater\"\nversion = \"")
            .expect("tauri-plugin-updater in Cargo.lock");
        let rest = &lock[at + "name = \"tauri-plugin-updater\"\nversion = \"".len()..];
        let ver = &rest[..rest.find('"').unwrap()];
        assert_eq!(MANIFEST_USER_AGENT, format!("tauri-plugin-updater/{ver}"));
    }
}
