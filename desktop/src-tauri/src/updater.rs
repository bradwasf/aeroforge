//! Update state machine around tauri-plugin-updater (docs/design/desktop-updater.md §3).
//!
//! check (channel manifests, strict "newer than", policy-checked URLs) → download (progress,
//! minisign + signed-version verification inside the plugin) → install request → activity gate:
//! idle and confirmed → stop the service → install → restart; busy, dirty or unknown → deferred,
//! polled every 30 s, and when idle the user is asked again. Nothing installs without
//! `service::may_install(gate, confirmed)`.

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
    fn record_successful_check(&self, unix: u64);
    /// Stop the service before the app files are replaced.
    fn stop_service(&self);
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
        if let Ok(path) = std::env::var("AEROFORGE_TEST_EXTRA_CA") {
            if let Ok(pem) = std::fs::read(&path) {
                if let Ok(cert) = reqwest::Certificate::from_pem(&pem) {
                    b = b.tls_certs_merge([cert]);
                }
            }
        }
    }
    b
}

async fn check_one<R: Runtime>(
    app: &AppHandle<R>,
    url: &str,
    timeout: Duration,
) -> Result<Option<Update>, String> {
    let u = endpoints::check(url).map_err(|e| e.to_string())?;
    let updater = app
        .updater_builder()
        .endpoints(vec![u])
        .map_err(|e| e.to_string())?
        .timeout(timeout)
        .configure_client(configure)
        // strict "newer than": a manifest can never offer a downgrade
        .version_comparator(|current, remote| remote.version > current)
        .build()
        .map_err(|e| e.to_string())?;
    updater.check().await.map_err(|e| e.to_string())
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
    for url in endpoints::manifests(host.channel()) {
        match check_one(app, &url, CHECK_TIMEOUT).await {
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
        (Ok(a), Ok(b)) => a > b,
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
    let result = update
        .download(
            move |chunk, total| {
                received += chunk as u64;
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
        )
        .await;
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
    let gate = service::gate(service::API_PORT, host.token().as_deref()).await;
    crate::automation::log("gate", serde_json::to_value(&gate).unwrap_or_default());
    // the button press is the confirmation for an install that interrupts nothing
    if service::may_install(&gate, true) {
        install(app, host, &version).await?;
        return Ok("installing".into());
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
            let g = service::gate(service::API_PORT, host2.token().as_deref()).await;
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
    let gate = service::gate(service::API_PORT, host.token().as_deref()).await;
    if service::may_install(&gate, true) {
        install(app, host, &version).await?;
        Ok("installing".into())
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

async fn install<R: Runtime, H: Host>(
    app: &AppHandle<R>,
    host: &Arc<H>,
    version: &str,
) -> Result<(), String> {
    let st = app.state::<Updates>();
    let (update, bytes) = {
        let i = st.inner.lock().unwrap();
        match (&i.update, &i.bytes) {
            (Some(u), Some(b)) => (u.clone(), b.clone()),
            _ => return Err("the downloaded update is missing".into()),
        }
    };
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
            app.restart();
        }
        Err(e) => {
            let m = format!("installation failed: {e}. The installed version was not changed.");
            st.set(app, Phase::Error { message: m.clone() });
            Err(m)
        }
    }
}

/// Last successful check in this session (Unix seconds).
pub fn last_check_ok<R: Runtime>(app: &AppHandle<R>) -> Option<u64> {
    app.state::<Updates>().inner.lock().unwrap().last_check_ok
}
