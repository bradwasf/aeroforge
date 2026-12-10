//! Lifecycle-test hook (docs/design/desktop-updater.md §6.2). **Compiled only into
//! `throwaway-test-key` builds**; in release builds every function here is a no-op.
//!
//! `AEROFORGE_TEST_LOG=<file>` appends one JSON object per event. `AEROFORGE_TEST_AUTOMATION`
//! selects a scenario:
//! * `report` — log the start-up state and exit;
//! * `update` — check, download, request the install; if deferred, wait until the app asks
//!   for confirmation, log `confirmation_requested`, confirm, install and restart. After the
//!   restart (same environment) the new version logs its state and, finding no newer update,
//!   exits;
//! * `check` — check and download only, log the outcome and exit (signature-rejection tests);
//! * `restore-settings-latest` — restore the newest desktop-settings backup and exit.

#[cfg(feature = "throwaway-test-key")]
mod imp {
    use std::io::Write as _;
    use std::sync::Arc;
    use std::time::Duration;

    use tauri::{AppHandle, Manager, Runtime};

    use crate::Shell;
    use crate::updater::{self, Phase, Updates};

    pub fn log(event: &str, data: serde_json::Value) {
        let Ok(path) = std::env::var("AEROFORGE_TEST_LOG") else {
            return;
        };
        let line = serde_json::json!({
            "t": crate::settings::now_unix(),
            "pid": std::process::id(),
            "version": env!("CARGO_PKG_VERSION"),
            "event": event,
            "data": data,
        });
        if let Ok(mut f) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
        {
            let _ = writeln!(f, "{line}");
        }
    }

    pub fn mode() -> Option<String> {
        std::env::var("AEROFORGE_TEST_AUTOMATION").ok()
    }

    async fn wait_phase<R: Runtime>(
        app: &AppHandle<R>,
        pred: impl Fn(&Phase) -> bool,
        secs: u64,
    ) -> Phase {
        for _ in 0..secs * 10 {
            let p = app.state::<Updates>().phase();
            if pred(&p) {
                return p;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        app.state::<Updates>().phase()
    }

    /// Run the selected scenario once the service is up (or failed).
    pub fn run<R: Runtime>(app: AppHandle<R>, shell: Arc<Shell>) {
        let Some(mode) = mode() else { return };
        tauri::async_runtime::spawn(async move {
            log("started", shell.snapshot_json(&app));
            match mode.as_str() {
                "report" => {}
                "check" => match updater::check(&app, &shell).await {
                    Ok(Some(v)) => {
                        log("check", serde_json::json!({"found": v}));
                        let r = updater::download(&app).await;
                        log(
                            "download",
                            serde_json::json!({"ok": r.is_ok(), "error": r.err()}),
                        );
                    }
                    Ok(None) => log("check", serde_json::json!({"found": null})),
                    Err(e) => log("check", serde_json::json!({"error": e})),
                },
                "update" => match updater::check(&app, &shell).await {
                    Ok(Some(v)) => {
                        log("check", serde_json::json!({"found": v}));
                        if let Err(e) = updater::download(&app).await {
                            log("download", serde_json::json!({"ok": false, "error": e}));
                        } else {
                            log("download", serde_json::json!({"ok": true}));
                            let r = updater::request_install(&app, &shell).await;
                            log("request_install", serde_json::json!({"result": r}));
                            if matches!(r.as_deref(), Ok("deferred")) {
                                let p = wait_phase(
                                    &app,
                                    |p| matches!(p, Phase::AwaitingConfirmation { .. }),
                                    600,
                                )
                                .await;
                                if matches!(p, Phase::AwaitingConfirmation { .. }) {
                                    log("confirmation_requested", serde_json::json!({}));
                                    let r = updater::confirm_install(&app, &shell).await;
                                    log("confirm_install", serde_json::json!({"result": r}));
                                } else {
                                    log("timeout", serde_json::to_value(&p).unwrap_or_default());
                                }
                            }
                            // a successful install restarts the process; reaching here means it did not
                            tokio::time::sleep(Duration::from_secs(1)).await;
                        }
                    }
                    Ok(None) => log("check", serde_json::json!({"found": null})),
                    Err(e) => log("check", serde_json::json!({"error": e})),
                },
                "restore-settings-latest" => {
                    let latest = shell.store.list_backups().into_iter().find(|b| b.intact);
                    let r = match latest {
                        Some(b) => shell
                            .store
                            .restore(&b.name)
                            .map(|p| p.display().to_string()),
                        None => Err("no backup".into()),
                    };
                    log("restore", serde_json::json!({"result": r}));
                }
                other => log("unknown_mode", serde_json::json!({"mode": other})),
            }
            log("exit", serde_json::json!({}));
            shell.stop_service_now();
            app.exit(0);
        });
    }
}

#[cfg(feature = "throwaway-test-key")]
pub use imp::{log, mode, run};

#[cfg(not(feature = "throwaway-test-key"))]
pub fn log(_event: &str, _data: serde_json::Value) {}

#[cfg(not(feature = "throwaway-test-key"))]
pub fn mode() -> Option<String> {
    None
}

#[cfg(not(feature = "throwaway-test-key"))]
pub fn run<R: tauri::Runtime>(_app: tauri::AppHandle<R>, _shell: std::sync::Arc<crate::Shell>) {}
