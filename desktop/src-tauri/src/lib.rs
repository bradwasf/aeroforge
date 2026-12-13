//! AeroForge desktop shell (Tauri v2): starts the local service as a sidecar (which serves the
//! web IDE on its own origin), signs the IDE window in with a one-time launch code, and
//! updates itself securely.
//! Design: `docs/design/desktop-updater.md`; module doc: `docs/modules/desktop.md`.

pub mod automation;
pub mod endpoints;
pub mod instance;
pub mod pubkey;
pub mod service;
pub mod settings;
pub mod updater;

use std::path::PathBuf;
use std::process::Child;
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::json;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::{
    AppHandle, Emitter, Manager, Runtime, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

use settings::{AutoCheck, Channel, LoadState};

/// The app version as the updater sees it (`tauri.conf.json` `version`, which
/// `scripts/version.py` keeps equal to VERSION). Set once at start-up.
pub static APP_VERSION: std::sync::OnceLock<String> = std::sync::OnceLock::new();

pub fn app_version() -> &'static str {
    APP_VERSION
        .get()
        .map(String::as_str)
        .unwrap_or(env!("CARGO_PKG_VERSION"))
}
/// The data folder's instance lock (instance.rs), held for the life of the process.
static INSTANCE_LOCK: std::sync::OnceLock<std::fs::File> = std::sync::OnceLock::new();

const AUTO_CHECK_INTERVAL_S: u64 = 24 * 3600;
const AUTO_CHECK_DELAY: Duration = Duration::from_secs(30);

/// Everything the shell owns at run time.
pub struct Shell {
    pub data_dir: PathBuf,
    pub store: settings::Store,
    pub settings: Mutex<settings::Settings>,
    pub settings_state: LoadState,
    pub read_only: bool,
    /// None when the bundled runtime or web IDE is missing (`missing` says which).
    pub sidecar: Option<service::Sidecar>,
    pub missing: Option<String>,
    /// The loopback port the service runs on (or was last started on): the sidecar's
    /// preferred port, or the free port `start_service` fell back to when it was taken.
    pub port: AtomicU16,
    pub home_state: Mutex<Option<service::HomeState>>,
    pub child: Mutex<Option<Child>>,
    pub token: Mutex<Option<String>>,
    pub service_error: Mutex<Option<String>>,
    /// One-time launch code waiting to be handed to the IDE page once it has loaded.
    pub pending_launch: Mutex<Option<String>>,
}

impl updater::Host for Shell {
    fn channel(&self) -> Channel {
        self.settings.lock().unwrap().channel
    }
    fn token(&self) -> Option<String> {
        self.live_token()
    }
    fn port(&self) -> u16 {
        Shell::port(self)
    }
    fn record_successful_check(&self, unix: u64) {
        let mut s = self.settings.lock().unwrap();
        s.last_check_unix = Some(unix);
        if !self.read_only {
            let _ = self.store.write(&s);
        }
    }
    fn stop_service(&self) {
        self.stop_service_now();
    }
    fn restart_service<R: Runtime>(this: Arc<Self>, app: &AppHandle<R>) {
        start_service(app.clone(), this, false);
    }
}

impl Shell {
    /// The port the service runs on (see [`Shell::port`] field).
    pub fn port(&self) -> u16 {
        self.port.load(Ordering::SeqCst)
    }

    /// True while the service this shell started is still running. A service that exited
    /// left its port free for any other program, so nothing is sent there in its name.
    pub fn service_alive(&self) -> bool {
        service::child_running(self.child.lock().unwrap().as_mut())
    }

    /// The service token, only while the service that announced it still runs (see
    /// [`Shell::service_alive`]): the token never goes to a port another program now holds.
    pub fn live_token(&self) -> Option<String> {
        let token = self.token.lock().unwrap().clone()?;
        self.service_alive().then_some(token)
    }

    pub fn stop_service_now(&self) {
        *self.pending_launch.lock().unwrap() = None;
        if let Some(mut c) = self.child.lock().unwrap().take() {
            service::stop(&mut c, service::STOP_GRACE);
        }
        *self.token.lock().unwrap() = None;
    }

    fn update_settings(&self, f: impl FnOnce(&mut settings::Settings)) -> Result<(), String> {
        if self.read_only {
            return Err(
                "settings are read-only in this session (see the data status above)".into(),
            );
        }
        let mut s = self.settings.lock().unwrap();
        f(&mut s);
        self.store.write(&s).map_err(|e| e.to_string())
    }

    /// State shown by the Updates window (no secrets: the token is never included).
    pub fn snapshot_json<R: Runtime>(&self, app: &AppHandle<R>) -> serde_json::Value {
        let s = self.settings.lock().unwrap().clone();
        let key = match pubkey::validate(updater::PUBKEY) {
            Ok(k) => {
                json!({"kind": format!("{:?}", k.kind).to_lowercase(), "key_id": k.key_id, "problem": null})
            }
            Err(e) => json!({"kind": updater::KEY_KIND, "key_id": null, "problem": e.to_string()}),
        };
        json!({
            "version": app_version(),
            "test_build": updater::TEST_BUILD,
            "key": key,
            "phase": app.state::<updater::Updates>().phase(),
            "settings": {
                "auto_check": s.auto_check,
                "channel": s.channel,
                "last_check_unix": s.last_check_unix,
                "read_only": self.read_only,
            },
            "settings_state": self.settings_state,
            "home_state": *self.home_state.lock().unwrap(),
            "service": {
                "running": self.token.lock().unwrap().is_some(),
                "port": self.port(),
                "error": *self.service_error.lock().unwrap(),
            },
            "data_dir": self.data_dir,
            "releases_page": endpoints::RELEASES_PAGE,
        })
    }
}

fn data_dir<R: Runtime>(app: &AppHandle<R>) -> PathBuf {
    #[cfg(feature = "throwaway-test-key")]
    if let Ok(d) = std::env::var("AEROFORGE_DESKTOP_DATA_DIR") {
        return PathBuf::from(d);
    }
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from(".aeroforge-desktop"))
}

fn dev_override(var: &str) -> Option<PathBuf> {
    if cfg!(debug_assertions) || updater::TEST_BUILD {
        std::env::var_os(var).map(PathBuf::from)
    } else {
        None
    }
}

fn locate_runtime<R: Runtime>(app: &AppHandle<R>) -> Option<PathBuf> {
    if let Some(p) = dev_override("AEROFORGE_DESKTOP_PYTHON") {
        return Some(p);
    }
    let res = app.path().resource_dir().ok()?;
    let py = service::bundled_python(&res.join("runtime"));
    py.is_file().then_some(py)
}

fn locate_web<R: Runtime>(app: &AppHandle<R>) -> Option<PathBuf> {
    if let Some(p) = dev_override("AEROFORGE_DESKTOP_WEB_ROOT") {
        return Some(p);
    }
    let w = app.path().resource_dir().ok()?.join("web");
    w.join("index.html").is_file().then_some(w)
}

/// Show (and optionally focus) the Updates & Data window, creating it if needed.
pub fn show_updates_window<R: Runtime>(app: &AppHandle<R>, focus: bool) {
    if let Some(w) = app.get_webview_window("updates") {
        let _ = w.show();
        if focus {
            let _ = w.set_focus();
        }
        return;
    }
    let _ = WebviewWindowBuilder::new(app, "updates", WebviewUrl::App("index.html".into()))
        .title("AeroForge — Updates & Data")
        .inner_size(600.0, 720.0)
        .focused(focus)
        .build();
}

/// The main window may show the app's own pages and the IDE on the service's origin, on the
/// port the service actually runs on (`port`), nothing else.
fn allowed_navigation(url: &tauri::Url, port: u16) -> bool {
    url.scheme() == "tauri"
        || url.host_str() == Some("tauri.localhost")
        || (url.scheme() == "http"
            && url.host_str() == Some("127.0.0.1")
            && url.port() == Some(port))
}

/// Bring the main window to the front (a second instance asked: instance.rs).
fn bring_to_front<R: Runtime>(app: &AppHandle<R>) {
    automation::log("activated", json!({}));
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Show why this second instance cannot start (DV-31): the running instance did not answer.
fn show_already_running<R: Runtime>(app: &tauri::App<R>, msg: &'static str) -> tauri::Result<()> {
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("starting.html".into()))
        .title("AeroForge")
        .inner_size(640.0, 360.0)
        .on_navigation(|url| url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost"))
        .on_page_load(move |w, payload| {
            if payload.event() == tauri::webview::PageLoadEvent::Finished {
                let _ = w.eval(format!(
                    "document.getElementById('msg').textContent = {};",
                    serde_json::to_string(msg).unwrap_or_default()
                ));
            }
        })
        .build()?;
    Ok(())
}

/// Start (or, after a failed install, restart) the service. `first` runs the test-build
/// automation scenario once it is up; a restart does not run it again.
/// How long a termination signal waits for the drain answer before stopping anyway.
const SIGNAL_DRAIN_TIMEOUT: Duration = Duration::from_secs(2);

/// On SIGTERM/SIGINT/SIGHUP (Windows: console close, logoff, shutdown, Ctrl-C) stop the
/// service the way an install does (drain: no new runs; then stop, bounded by
/// `service::STOP_GRACE`) and exit. Without this the default action would end the shell at
/// once and leave the service to notice on its own (it does: `--exit-with-parent-pipe`).
fn exit_on_termination_signal<R: Runtime>(app: AppHandle<R>, shell: Arc<Shell>) {
    tauri::async_runtime::spawn(async move {
        let sig = service::termination_signal().await;
        instance::stop_answering();
        automation::log("signal_shutdown", json!({ "signal": sig }));
        // the handlers replaced the default action: make sure the process ends regardless
        std::thread::spawn(|| {
            std::thread::sleep(SIGNAL_DRAIN_TIMEOUT + service::STOP_GRACE + Duration::from_secs(3));
            std::process::exit(0);
        });
        let token = shell.live_token();
        let drained = tokio::time::timeout(
            SIGNAL_DRAIN_TIMEOUT,
            service::drain(shell.port(), token.as_deref(), true),
        )
        .await;
        automation::log("drain", json!({ "for": sig, "answered": drained.is_ok() }));
        let s = shell.clone();
        let _ = tauri::async_runtime::spawn_blocking(move || s.stop_service_now()).await;
        automation::log("signal_stopped", json!({ "signal": sig }));
        app.exit(0);
    });
}

/// How many ports `start_service` tries when other programs keep taking the chosen one.
const START_PORT_ATTEMPTS: usize = 3;

fn start_service<R: Runtime>(app: AppHandle<R>, shell: Arc<Shell>, first: bool) {
    std::thread::spawn(move || {
        let fail = |msg: String| {
            *shell.service_error.lock().unwrap() = Some(msg.clone());
            automation::log("service_error", json!({"error": msg}));
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.eval(format!(
                    "document.getElementById('msg').textContent = {};",
                    serde_json::to_string(&msg).unwrap_or_default()
                ));
            }
            show_updates_window(&app, true);
            let _ = app.emit_to("updates", "updates://refresh", ());
            // test builds: run the scenario anyway (it logs the failure and exits)
            if first {
                automation::run(app.clone(), shell.clone());
            }
        };
        let Some(sidecar) = shell.sidecar.clone() else {
            return fail(shell.missing.clone().unwrap_or_default());
        };
        // another AeroForge process (a restore) holds the home and reports progress: say so
        // in the starting window while the migrate waits for it (issue #152)
        let home = sidecar.migrate_home(&|progress: &str| {
            if let Some(w) = app.get_webview_window("main") {
                let text = format!("Waiting for another AeroForge process to finish: {progress}…");
                let _ = w.eval(format!(
                    "document.getElementById('msg').textContent = {};",
                    serde_json::to_string(&text).unwrap_or_default()
                ));
            }
        });
        automation::log(
            "home_state",
            serde_json::to_value(&home).unwrap_or_default(),
        );
        *shell.home_state.lock().unwrap() = Some(home.clone());
        if let service::HomeState::InUse { message } = &home {
            return fail(message.clone());
        }
        if !matches!(home, service::HomeState::Ready { .. }) {
            return fail(
                "Your AeroForge data needs attention before the service can start: see Data below."
                    .into(),
            );
        }
        seed_components(&app, &sidecar);
        // The preferred port when it is free, else a free loopback port; if another program
        // takes the chosen port while the service starts, try again with a new one.
        // A fallback port that worked before is tried first, so the IDE keeps its origin (and
        // the page state kept per origin) from one start to the next.
        let remembered = sidecar.remembered_port();
        let mut tried = Vec::new();
        let (sidecar, child, token) = loop {
            let Some(port) = service::choose_port_from(sidecar.port, remembered, &tried) else {
                return fail("No free local port was found for the AeroForge service.".into());
            };
            tried.push(port);
            let sidecar = service::Sidecar {
                port,
                ..sidecar.clone()
            };
            shell.port.store(port, Ordering::SeqCst);
            automation::log(
                "service_port",
                json!({"port": port, "preferred": port == service::API_PORT,
                   "remembered": Some(port) == remembered}),
            );
            let retry = |e: &str| e == service::PORT_TAKEN && tried.len() < START_PORT_ATTEMPTS;
            let (mut child, ready) =
                match sidecar.spawn(&shell.data_dir.join("logs").join("service.log")) {
                    Ok(c) => c,
                    Err(e) if retry(&e.to_string()) => continue,
                    Err(e) => return fail(e.to_string()),
                };
            match sidecar.wait_token(&mut child, &ready, Duration::from_secs(120)) {
                Ok(t) => break (sidecar, child, t),
                Err(e) => {
                    service::stop(&mut child, Duration::from_secs(2));
                    if retry(&e) {
                        continue;
                    }
                    return fail(e);
                }
            }
        };
        *shell.child.lock().unwrap() = Some(child);
        if sidecar.port != service::API_PORT {
            sidecar.remember_port();
        }
        let healthy = tauri::async_runtime::block_on(async {
            for _ in 0..300 {
                if service::get_json(sidecar.port, "/api/health", None, Duration::from_secs(2))
                    .await
                    .is_ok()
                {
                    return true;
                }
                tokio::time::sleep(Duration::from_millis(100)).await;
            }
            false
        });
        if !healthy {
            shell.stop_service_now();
            return fail("The AeroForge service started but does not answer.".into());
        }
        if !shell.service_alive() {
            // its port may already belong to another program: the token never goes there
            shell.stop_service_now();
            return fail("The AeroForge service stopped while it was starting.".into());
        }
        *shell.token.lock().unwrap() = Some(token.clone());
        // Sign the IDE window in: a one-time code (never the token, never in a URL), handed to
        // the page by `hand_over_launch_code` when the IDE has loaded.
        match tauri::async_runtime::block_on(service::launch_code(sidecar.port, &token)) {
            Ok(code) => *shell.pending_launch.lock().unwrap() = Some(code),
            Err(e) => {
                shell.stop_service_now();
                return fail(format!(
                    "The AeroForge service refused to sign in the IDE ({e})."
                ));
            }
        }
        if let Some(w) = app.get_webview_window("main")
            && let Ok(url) = format!("{}/", sidecar.origin()).parse()
        {
            let r = w.navigate(url);
            automation::log(
                "navigate",
                json!({"ok": r.is_ok(), "error": r.err().map(|e| e.to_string())}),
            );
        }
        automation::log("service_ready", json!({}));
        let _ = app.emit_to("updates", "updates://refresh", ());
        if first {
            automation::run(app.clone(), shell.clone());
        }
    });
}

/// T23 pre-seeding (service.rs `components_seed_needed`): import the installer's components
/// bundle into the user's store on the first start of this version. Failures are reported in
/// the log and never block the app (the components stay installable from the bundle later).
fn seed_components<R: Runtime>(app: &AppHandle<R>, sidecar: &service::Sidecar) {
    let Ok(res) = app.path().resource_dir() else {
        return;
    };
    let bundle = res.join("components").join("components.tar");
    let marker = service::components_marker(&sidecar.state_dir, &bundle, &sidecar.app_version);
    if !service::components_seed_needed(&bundle, &marker) {
        return;
    }
    if !sidecar.has_component_manager() {
        automation::log(
            "components",
            json!({"seeded": false, "reason": "no aeroforge.components"}),
        );
        return;
    }
    let r = sidecar.import_components(&bundle);
    if r.is_ok() {
        let _ = std::fs::create_dir_all(&sidecar.state_dir);
        let _ = std::fs::write(&marker, b"");
    }
    log::warn!("components import: {r:?}");
    automation::log(
        "components",
        json!({"seeded": r.is_ok(), "result": r.as_ref().ok(), "error": r.as_ref().err()}),
    );
}

/// The IDE page finished loading: give it the pending launch code, once, by dispatching the
/// in-page `aeroforge:launch` event (web `api/auth.ts`). Only the main window on the service's
/// origin receives it; the code is single-use and expires after 300 s.
fn hand_over_launch_code<R: Runtime>(w: &WebviewWindow<R>, url: &tauri::Url) {
    let Some(shell) = w.try_state::<Arc<Shell>>() else {
        return;
    };
    if shell.sidecar.is_none() {
        return;
    }
    let port = shell.port();
    if w.label() != "main"
        || url.scheme() != "http"
        || url.host_str() != Some("127.0.0.1")
        || url.port() != Some(port)
    {
        return;
    }
    let Some(code) = shell.pending_launch.lock().unwrap().take() else {
        automation::log("launch_handoff", json!({"pending": false}));
        return;
    };
    // the code matches [A-Za-z0-9_-]; JSON-encode it anyway. WebKit reports "finished" while
    // the document is still `interactive`, before the IDE's module script has installed its
    // listener (measured, lifecycle L0): dispatch only once the page's `load` event has fired.
    let lit = serde_json::to_string(&code).unwrap_or_default();
    let r = w.eval(format!(
        "(() => {{ const go = () => window.dispatchEvent(new CustomEvent('aeroforge:launch', \
         {{detail: {lit}}})); if (document.readyState === 'complete') go(); \
         else window.addEventListener('load', go, {{once: true}}); }})();"
    ));
    automation::log(
        "launch_handoff",
        json!({"pending": true, "eval_ok": r.is_ok(), "error": r.err().map(|e| e.to_string())}),
    );
}

fn schedule_auto_check<R: Runtime>(app: AppHandle<R>, shell: Arc<Shell>) {
    // automation scenarios drive the updater themselves; only `idle` (L10) keeps the real
    // scheduled check so the test can observe exactly what it does
    if automation::mode().is_some_and(|m| m != "idle") {
        return;
    }
    let s = shell.settings.lock().unwrap().clone();
    if s.auto_check != AutoCheck::On || app.state::<updater::Updates>().disabled() {
        return;
    }
    let due = s
        .last_check_unix
        .is_none_or(|t| settings::now_unix().saturating_sub(t) >= AUTO_CHECK_INTERVAL_S);
    if !due {
        return;
    }
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(automation::auto_check_delay().unwrap_or(AUTO_CHECK_DELAY)).await;
        // failures are silent (shown only inside the Updates window); never a dialog
        if let Ok(Some(v)) = updater::check(&app, &shell).await {
            set_menu_update_label(&app, Some(&v));
            show_updates_window(&app, false);
        }
    });
}

fn set_menu_update_label<R: Runtime>(app: &AppHandle<R>, version: Option<&str>) {
    if let Some(menu) = app.menu()
        && let Some(item) = menu
            .get("check_updates")
            .and_then(|i| i.as_menuitem().cloned())
    {
        let _ = item.set_text(match version {
            Some(v) => format!("Update Available: {v}…"),
            None => "Check for Updates…".into(),
        });
    }
}

fn build_menu<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<Menu<R>> {
    let menu = Menu::default(app)?;
    let check = MenuItem::with_id(
        app,
        "check_updates",
        "Check for Updates…",
        true,
        None::<&str>,
    )?;
    let data = MenuItem::with_id(app, "show_updates", "Updates & Data…", true, None::<&str>)?;
    if let Some(first) = menu
        .items()?
        .into_iter()
        .next()
        .and_then(|i| i.as_submenu().cloned())
    {
        first.insert(&check, 1)?;
        first.insert(&data, 2)?;
        first.insert(&PredefinedMenuItem::separator(app)?, 3)?;
    }
    Ok(menu)
}

// ----------------------------------------------------------------------------------------------
// commands (allowed only for the local "updates" window; the IDE window has no capability)
// ----------------------------------------------------------------------------------------------
fn only_updates<R: Runtime>(w: &WebviewWindow<R>) -> Result<(), String> {
    if w.label() == "updates" {
        Ok(())
    } else {
        Err("not allowed from this window".into())
    }
}

type ShellState<'a> = tauri::State<'a, Arc<Shell>>;

#[tauri::command]
fn updates_state<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<serde_json::Value, String> {
    only_updates(&w)?;
    Ok(shell.snapshot_json(&app))
}

#[tauri::command]
async fn updates_check<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<Option<String>, String> {
    only_updates(&w)?;
    let shell = shell.inner().clone();
    let r = updater::check(&app, &shell).await;
    if let Ok(v) = &r {
        set_menu_update_label(&app, v.as_deref());
    }
    r
}

#[tauri::command]
async fn updates_download<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
) -> Result<(), String> {
    only_updates(&w)?;
    updater::download(&app).await
}

#[tauri::command]
async fn updates_request_install<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<String, String> {
    only_updates(&w)?;
    let shell = shell.inner().clone();
    updater::request_install(&app, &shell).await
}

#[tauri::command]
async fn updates_confirm_install<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<String, String> {
    only_updates(&w)?;
    let shell = shell.inner().clone();
    updater::confirm_install(&app, &shell).await
}

#[tauri::command]
fn updates_cancel_install<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
) -> Result<(), String> {
    only_updates(&w)?;
    updater::cancel_install(&app);
    Ok(())
}

#[tauri::command]
fn updates_set_auto_check<R: Runtime>(
    app: AppHandle<R>,
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
    value: AutoCheck,
) -> Result<(), String> {
    only_updates(&w)?;
    shell.update_settings(|s| s.auto_check = value)?;
    if value == AutoCheck::On {
        schedule_auto_check(app, shell.inner().clone());
    }
    Ok(())
}

#[tauri::command]
fn updates_set_channel<R: Runtime>(
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
    value: Channel,
) -> Result<(), String> {
    only_updates(&w)?;
    shell.update_settings(|s| s.channel = value)
}

#[tauri::command]
fn updates_open_releases<R: Runtime>(w: WebviewWindow<R>) -> Result<(), String> {
    only_updates(&w)?;
    let url = endpoints::RELEASES_PAGE; // a constant: nothing from the page reaches the command
    let status = if cfg!(target_os = "macos") {
        service::command("open").arg(url).status()
    } else if cfg!(windows) {
        service::command("explorer").arg(url).status()
    } else {
        service::command("xdg-open").arg(url).status()
    };
    status.map(|_| ()).map_err(|e| e.to_string())
}

#[tauri::command]
fn data_backups<R: Runtime>(
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<serde_json::Value, String> {
    only_updates(&w)?;
    let home = match &shell.sidecar {
        Some(sc) => sc
            .datastore(&["backups", "--backups", &sc.home_backups.to_string_lossy()])
            .map(|v| v["backups"].clone())
            .unwrap_or_else(|e| json!({"error": e})),
        None => json!([]),
    };
    Ok(json!({"settings": shell.store.list_backups(), "home": home}))
}

#[tauri::command]
fn data_restore<R: Runtime>(
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
    store: String,
    name: String,
) -> Result<String, String> {
    only_updates(&w)?;
    match store.as_str() {
        "settings" => shell
            .store
            .restore(&name)
            .map(|_| "Desktop settings restored. Restart AeroForge to use them.".into()),
        "home" => {
            if shell.token.lock().unwrap().is_some() {
                return Err(
                    "quit AeroForge's running service first: restart the app; the restore \
                            is offered while the service is stopped"
                        .into(),
                );
            }
            let sc = shell.sidecar.as_ref().ok_or("no service runtime")?;
            sc.datastore(&[
                "restore",
                "--home",
                &sc.home.to_string_lossy(),
                "--backups",
                &sc.home_backups.to_string_lossy(),
                "--backup",
                &name,
            ])
            .map(|_| "Project data restored. Restart AeroForge.".into())
        }
        _ => Err("unknown store".into()),
    }
}

/// Solvers the service can use, plus what this installation bundles (guided installation:
/// the Updates & Data window shows how to add a missing one, docs/install/solvers.md).
#[tauri::command]
async fn components_status<R: Runtime>(
    w: WebviewWindow<R>,
    shell: ShellState<'_>,
) -> Result<serde_json::Value, String> {
    only_updates(&w)?;
    let shell = shell.inner().clone();
    let bundled = shell
        .sidecar
        .as_ref()
        .and_then(|s| s.tools_dir.as_ref())
        .and_then(|t| std::fs::read_to_string(t.join("SOLVERS.json")).ok())
        .and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok());
    let token = shell.live_token();
    let solvers = match (&shell.sidecar, token) {
        (Some(_), Some(t)) => {
            service::get_json(
                shell.port(),
                "/api/solvers",
                Some(&t),
                Duration::from_secs(10),
            )
            .await
        }
        _ => Err("the AeroForge service is not running".into()),
    };
    Ok(json!({
        "platform": std::env::consts::OS,
        "arch": std::env::consts::ARCH,
        "user_tools_dir": service::user_tools_dir(&shell.data_dir),
        "bundled": bundled,
        "solvers": solvers.as_ref().ok(),
        "error": solvers.err(),
    }))
}

/// Entry point.
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(
            tauri_plugin_updater::Builder::new()
                .pubkey(updater::PUBKEY)
                .build(),
        )
        .manage(updater::Updates::new())
        .menu(build_menu)
        .on_menu_event(|app, ev| match ev.id().as_ref() {
            "check_updates" => {
                show_updates_window(app, true);
                let _ = app.emit_to("updates", "updates://check", ());
            }
            "show_updates" => show_updates_window(app, true),
            _ => {}
        })
        .setup(|app| {
            let handle = app.handle().clone();
            let data = data_dir(&handle);
            std::fs::create_dir_all(&data)?;
            let _ = APP_VERSION.set(handle.package_info().version.to_string());
            // DV-31: one instance per data folder, decided before anything in it is touched.
            // A second instance starts no service and reads no token: it asks the running one
            // to come to the front and exits; it takes over only from an instance that exits.
            let mut claim = instance::claim_waiting(&data, instance::RACE_WAIT);
            if matches!(claim, instance::Claim::Running) {
                if instance::request_activation(&data, instance::HANDOFF_WAIT) {
                    automation::log(
                        "service_error",
                        json!({"error": instance::ALREADY_RUNNING, "second_instance": true}),
                    );
                    std::process::exit(0);
                }
                claim = instance::claim_waiting(&data, instance::EXITING_WAIT);
            }
            match claim {
                instance::Claim::First(lock) => {
                    let _ = INSTANCE_LOCK.set(lock);
                    let h = handle.clone();
                    instance::serve_activation(data.clone(), move || bring_to_front(&h));
                }
                instance::Claim::Running => {
                    let msg = instance::ALREADY_RUNNING_NO_ANSWER;
                    automation::log(
                        "service_error",
                        json!({"error": msg, "second_instance": true}),
                    );
                    show_already_running(app, msg)?;
                    return Ok(());
                }
                instance::Claim::Unavailable(e) => {
                    // the service's own home lock still refuses a second service
                    automation::log("instance_lock", json!({"available": false, "error": e}));
                }
            }
            let store = settings::Store::new(&data, app_version());
            let loaded = store.load();
            automation::log(
                "settings_state",
                serde_json::to_value(&loaded.state).unwrap_or_default(),
            );
            let (runtime, web) = (locate_runtime(&handle), locate_web(&handle));
            let missing = match (&runtime, &web) {
                (None, _) => Some(
                    "The bundled AeroForge service runtime is missing from this installation."
                        .to_string(),
                ),
                (_, None) => {
                    Some("The bundled web IDE is missing from this installation.".to_string())
                }
                _ => None,
            };
            let sidecar = runtime.zip(web).map(|(python, web_root)| service::Sidecar {
                tools_dir: service::choose_tools(&python, &data),
                python,
                home: data.join("home"),
                state_dir: data.join("state"),
                home_backups: data.join("backups").join("home"),
                port: service::API_PORT,
                app_version: app_version().into(),
                web_root,
            });
            let ask = loaded.settings.auto_check == AutoCheck::Ask;
            let needs_attention = !matches!(
                loaded.state,
                LoadState::Created | LoadState::Current | LoadState::Migrated { .. }
            );
            let shell = Arc::new(Shell {
                data_dir: data,
                store,
                settings: Mutex::new(loaded.settings),
                settings_state: loaded.state,
                read_only: loaded.read_only,
                sidecar,
                missing,
                port: AtomicU16::new(service::API_PORT),
                home_state: Mutex::new(None),
                child: Mutex::new(None),
                token: Mutex::new(None),
                service_error: Mutex::new(None),
                pending_launch: Mutex::new(None),
            });
            app.manage(shell.clone());

            let title = if updater::TEST_BUILD {
                "AeroForge — TEST BUILD (not for distribution)"
            } else {
                "AeroForge"
            };
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("starting.html".into()))
                .title(title)
                .inner_size(1440.0, 900.0)
                .on_navigation({
                    let shell = shell.clone();
                    move |url| allowed_navigation(url, shell.port())
                })
                .on_page_load(|w, payload| {
                    automation::log(
                        "page_load",
                        json!({"url": payload.url().as_str().split('#').next(),
                               "finished": payload.event() == tauri::webview::PageLoadEvent::Finished}),
                    );
                    if payload.event() == tauri::webview::PageLoadEvent::Finished {
                        hand_over_launch_code(&w, payload.url());
                    }
                })
                .build()?;
            if (ask || needs_attention) && automation::mode().is_none() {
                show_updates_window(&handle, needs_attention);
            }
            exit_on_termination_signal(handle.clone(), shell.clone());
            start_service(handle.clone(), shell.clone(), true);
            schedule_auto_check(handle, shell);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            updates_state,
            updates_check,
            updates_download,
            updates_request_install,
            updates_confirm_install,
            updates_cancel_install,
            updates_set_auto_check,
            updates_set_channel,
            updates_open_releases,
            data_backups,
            data_restore,
            components_status,
        ])
        .build(tauri::generate_context!())
        .expect("error while building the AeroForge desktop app");
    app.run(|app, event| {
        if let tauri::RunEvent::ExitRequested { .. } | tauri::RunEvent::Exit = event {
            instance::stop_answering();
        }
        if let tauri::RunEvent::Exit = event
            && let Some(shell) = app.try_state::<Arc<Shell>>()
        {
            shell.stop_service_now();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn navigation_is_limited_to_the_app_and_the_ide_origin() {
        let ok = [
            "tauri://localhost/starting.html",
            "http://tauri.localhost/x",
            "http://127.0.0.1:47610/",
            "http://127.0.0.1:47610/projects/x",
        ];
        let bad = [
            "https://evil.example/",
            "http://127.0.0.1:47611/",
            "http://localhost:47610/",
            "https://127.0.0.1:47610/",
            "file:///etc/passwd",
        ];
        for u in ok {
            assert!(allowed_navigation(&u.parse().unwrap(), 47610), "{u}");
        }
        for u in bad {
            assert!(!allowed_navigation(&u.parse().unwrap(), 47610), "{u}");
        }
    }

    /// After a fallback the IDE origin is the port the service really runs on, and the
    /// preferred port is no longer allowed.
    #[test]
    fn navigation_follows_the_port_in_use() {
        let at = |u: &str, port| allowed_navigation(&u.parse().unwrap(), port);
        assert!(at("http://127.0.0.1:51234/projects/x", 51234));
        assert!(!at("http://127.0.0.1:47610/", 51234));
        assert!(!at("http://localhost:51234/", 51234));
        assert!(at("tauri://localhost/starting.html", 51234));
    }

    #[test]
    fn embedded_key_kind_matches_the_build() {
        let test_build = std::hint::black_box(updater::TEST_BUILD);
        match updater::KEY_KIND {
            "none" => assert!(pubkey::validate(updater::PUBKEY).is_err()),
            "test" => assert!(test_build),
            "production" => assert!(!test_build),
            other => panic!("unexpected key kind {other}"),
        }
    }
}
