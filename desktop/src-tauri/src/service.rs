//! The local AeroForge service as a sidecar: data migration before start, spawn, token,
//! health, activity (for update deferral) and shutdown.
//!
//! The shell talks to the service like any non-browser client of `docs/api.md`: loopback
//! only, `Host: 127.0.0.1:<port>`, no `Origin`, `Authorization: Bearer <per-start token>`
//! read from the owner-only token file. The token is never logged and never given to any
//! webview: the IDE window signs in with a one-time launch code (`POST /api/auth/launch-code`)
//! that the shell hands to the page by script (lib.rs `hand_over_launch_code`).
//!
//! The service serves the built IDE itself (`--ui-dir`) on its own origin, and
//! `--ui-origin http://127.0.0.1:<port>` replaces the default UI origins, so that origin is the
//! only one allowed (feat/web security model, docs/api.md).

use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body_util::{BodyExt as _, Full};
use hyper_util::rt::TokioIo;
use serde::{Deserialize, Serialize};

pub const API_PORT: u16 = 47610;

/// Exit code of `python -m aeroforge.project.datastore` for a home newer than supported.
pub const EXIT_DOWNGRADE: i32 = 3;

#[derive(Debug, Clone)]
pub struct Sidecar {
    /// The bundled interpreter (or, in debug/test builds, `AEROFORGE_DESKTOP_PYTHON`).
    pub python: PathBuf,
    pub home: PathBuf,
    pub state_dir: PathBuf,
    pub home_backups: PathBuf,
    pub port: u16,
    pub app_version: String,
    /// Built web UI the service serves on its own origin (`--ui-dir`).
    pub web_root: PathBuf,
    /// Bundled external solvers (`<runtime>/tools`, from `build_solvers.py`), given to the
    /// service as `AEROFORGE_TOOLS_DIR`; None when the runtime has none.
    pub tools_dir: Option<PathBuf>,
}

/// Result of `datastore migrate` (the home's data-format step, run before the service).
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum HomeState {
    Ready { detail: String },
    NewerThanSupported { message: String },
    MigrationFailed { message: String, restored: bool },
    Error { message: String },
}

/// The bundled solver directory next to the interpreter, if it holds any binaries.
pub fn bundled_tools(python: &Path) -> Option<PathBuf> {
    let runtime = if cfg!(windows) {
        python.parent()?
    } else {
        python.parent()?.parent()?
    };
    let t = runtime.join("tools");
    t.join("bin").is_dir().then_some(t)
}

/// The per-user folder for solvers the user builds (guided installation,
/// docs/install/solvers.md): `<app data>/tools`, with binaries in `bin/`. Used when the
/// installation bundles none, because apps started from the Dock, Finder or Start menu do not
/// see shell variables such as a user's `AEROFORGE_TOOLS_DIR`.
pub fn user_tools_dir(data: &Path) -> PathBuf {
    data.join("tools")
}

/// Bundled solvers if the installation has them, else the user's tools folder if it exists.
pub fn choose_tools(python: &Path, data: &Path) -> Option<PathBuf> {
    bundled_tools(python).or_else(|| {
        let u = user_tools_dir(data);
        u.join("bin").is_dir().then_some(u)
    })
}

/// T23 adapter (docs/design/component-manager.md §9.2 on feat/component-manager): the installer
/// ships an official components bundle as `<resources>/components/components.tar`; on the first
/// start of each installed version the shell imports it into the user's default component store
/// with `python -I -m aeroforge.components import-bundle <bundle> --json` (signatures verified by
/// the manager). Inactive until both the bundle and T23's `aeroforge.components` exist; the
/// interim solver path is `<runtime>/tools` (build_solvers.py). AEROFORGE_COMPONENTS_DIR is never
/// set by the shell, so the platform default store applies.
pub fn components_seed_needed(bundle: &Path, marker: &Path) -> bool {
    bundle.is_file() && !marker.is_file()
}

/// Marker name for one bundle file of one app version (size + version: no hashing of a large
/// file at every start).
pub fn components_marker(state_dir: &Path, bundle: &Path, app_version: &str) -> PathBuf {
    let size = std::fs::metadata(bundle).map(|m| m.len()).unwrap_or(0);
    state_dir.join(format!("components-seeded-{app_version}-{size}"))
}

impl Sidecar {
    /// Whether the bundled runtime has T23's component manager.
    pub fn has_component_manager(&self) -> bool {
        self.python_cmd()
            .args(["-c", "import aeroforge.components"])
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    }

    /// Import the installer's components bundle (T23 §9.2). Blocks.
    pub fn import_components(&self, bundle: &Path) -> Result<serde_json::Value, String> {
        let out = self
            .python_cmd()
            .args(["-m", "aeroforge.components", "import-bundle"])
            .arg(bundle)
            .arg("--json")
            .stdin(Stdio::null())
            .output()
            .map_err(|e| e.to_string())?;
        let body: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap_or_else(
            |_| serde_json::json!({"stdout": String::from_utf8_lossy(&out.stdout)}),
        );
        if out.status.success() {
            Ok(body)
        } else {
            Err(format!("import-bundle failed ({}): {body}", out.status))
        }
    }
}

/// Locate the interpreter inside the bundled runtime directory.
pub fn bundled_python(runtime: &Path) -> PathBuf {
    if cfg!(windows) {
        runtime.join("python.exe")
    } else {
        runtime.join("bin").join("python3")
    }
}

impl Sidecar {
    fn python_cmd(&self) -> Command {
        let mut c = Command::new(&self.python);
        // -I: isolated (ignore PYTHON* variables and the user site); the runtime is complete.
        // -B: never write bytecode: the installed bundle stays byte-identical (its signature,
        // read-only install locations, update integrity); the runtime ships precompiled .pyc.
        c.args(["-I", "-B"]);
        c.env_remove("PYTHONPATH").env_remove("PYTHONHOME");
        // No telemetry (docs/release/privacy.md): FastAPI >= 0.166 can export OpenTelemetry
        // data when FASTAPI_OTEL_AUTO_CONFIGURE/OTEL_* are set and an SDK is installed (none
        // is bundled). Never inherit such settings from the user's environment.
        for (k, _) in std::env::vars_os() {
            let k = k.to_string_lossy().to_string();
            if k.starts_with("OTEL_") || k.starts_with("FASTAPI_OTEL") {
                c.env_remove(&k);
            }
        }
        c.env("OTEL_SDK_DISABLED", "true");
        // bundled solvers first, else `<app data>/tools` (choose_tools); with neither, a user's
        // own AEROFORGE_TOOLS_DIR and PATH stay in effect
        if let Some(t) = &self.tools_dir {
            c.env("AEROFORGE_TOOLS_DIR", t);
        }
        c
    }

    /// Run the home migration with backup (downgrade guard included). Blocks.
    pub fn migrate_home(&self) -> HomeState {
        let out = self
            .python_cmd()
            .args([
                "-m",
                "aeroforge.project.datastore",
                "--json",
                "migrate",
                "--home",
            ])
            .arg(&self.home)
            .arg("--backups")
            .arg(&self.home_backups)
            .args(["--app-version", &self.app_version])
            .stdin(Stdio::null())
            .output();
        let out = match out {
            Ok(o) => o,
            Err(e) => {
                return HomeState::Error {
                    message: format!("cannot run the service runtime: {e}"),
                };
            }
        };
        let last = String::from_utf8_lossy(&out.stdout)
            .lines()
            .last()
            .unwrap_or("")
            .to_string();
        let doc: serde_json::Value = serde_json::from_str(&last).unwrap_or_default();
        let msg = doc["message"].as_str().unwrap_or("").to_string();
        match out.status.code() {
            Some(0) => HomeState::Ready {
                detail: format!(
                    "{} ({} -> {})",
                    doc["state"].as_str().unwrap_or("?"),
                    doc["from"],
                    doc["to"]
                ),
            },
            Some(EXIT_DOWNGRADE) => HomeState::NewerThanSupported { message: msg },
            Some(1) if doc["error"] == "migration_failed" => HomeState::MigrationFailed {
                message: msg,
                restored: doc["restored"].as_bool().unwrap_or(false),
            },
            _ => HomeState::Error {
                message: if msg.is_empty() {
                    String::from_utf8_lossy(&out.stderr)
                        .chars()
                        .take(2000)
                        .collect()
                } else {
                    msg
                },
            },
        }
    }

    /// `datastore backups` / `restore` for the recovery UI.
    pub fn datastore(&self, args: &[&str]) -> Result<serde_json::Value, String> {
        let out = self
            .python_cmd()
            .args(["-m", "aeroforge.project.datastore", "--json"])
            .args(args)
            .stdin(Stdio::null())
            .output()
            .map_err(|e| e.to_string())?;
        let last = String::from_utf8_lossy(&out.stdout)
            .lines()
            .last()
            .unwrap_or("")
            .to_string();
        let doc: serde_json::Value = serde_json::from_str(&last)
            .map_err(|_| String::from_utf8_lossy(&out.stderr).into_owned())?;
        if out.status.success() {
            Ok(doc)
        } else {
            Err(doc["message"].as_str().unwrap_or("failed").into())
        }
    }

    pub fn token_file(&self) -> PathBuf {
        self.state_dir
            .join("server")
            .join(format!("api-token-{}", self.port))
    }

    /// Start `aeroforge-server` on 127.0.0.1:`port`.
    pub fn spawn(&self, log: &Path) -> std::io::Result<Child> {
        if port_in_use(self.port) {
            return Err(std::io::Error::other(format!(
                "127.0.0.1:{} is already in use (another AeroForge server or a development \
                 server?). Stop it and start AeroForge again.",
                self.port
            )));
        }
        if let Some(dir) = log.parent() {
            std::fs::create_dir_all(dir)?;
        }
        let logf = std::fs::File::create(log)?;
        let _ = std::fs::remove_file(self.token_file()); // never read a stale token
        let mut child = self
            .python_cmd()
            .args([
                "-m",
                "aeroforge.server.cli",
                "--port",
                &self.port.to_string(),
                "--home",
            ])
            .arg(&self.home)
            .arg("--state-dir")
            .arg(&self.state_dir)
            .arg("--ui-dir")
            .arg(&self.web_root)
            .arg("--ui-origin")
            .arg(self.origin())
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(logf.try_clone()?)
            .spawn()?;
        // `--ui-dir` is always explicit (the bundled IDE, never a checkout default) and
        // `--ui-origin` is the service's own origin, so no other local origin is accepted.
        // stdout is a pipe, so the service prints no launch link (it writes one to the
        // owner-only `<state>/server/launch-url-<port>`, which the shell does not use: it mints
        // its own code and hands it over in-page). stdout still carries uvicorn's access log;
        // it is copied to the log line by line, and any line that would carry a launch code is
        // dropped anyway (defence in depth for older services).
        if let Some(out) = child.stdout.take() {
            std::thread::spawn(move || copy_without_launch_codes(out, logf));
        }
        Ok(child)
    }

    /// The service's (and the IDE's) origin.
    pub fn origin(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }

    /// Wait for the token file written by the freshly started server.
    pub fn wait_token(&self, child: &mut Child, timeout: Duration) -> Result<String, String> {
        let deadline = Instant::now() + timeout;
        loop {
            if let Ok(t) = std::fs::read_to_string(self.token_file()) {
                let t = t.trim().to_string();
                if !t.is_empty() {
                    return Ok(t);
                }
            }
            if let Ok(Some(status)) = child.try_wait() {
                return Err(format!(
                    "the AeroForge service exited during start-up ({status})"
                ));
            }
            if Instant::now() > deadline {
                return Err("the AeroForge service did not start in time".into());
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }
}

/// Copy the service's stdout to `log`, dropping lines that carry a launch code.
fn copy_without_launch_codes(out: impl std::io::Read, mut log: std::fs::File) {
    use std::io::{BufRead as _, Write as _};
    for line in std::io::BufReader::new(out).lines() {
        let Ok(line) = line else { break };
        let line = if line_has_launch_code(&line) {
            "[a line with a one-time launch code was removed]".to_string()
        } else {
            line
        };
        let _ = writeln!(log, "{line}");
    }
}

fn line_has_launch_code(line: &str) -> bool {
    line.contains("launch=")
}

/// True when something accepts TCP connections on 127.0.0.1:`port`.
pub fn port_in_use(port: u16) -> bool {
    TcpStream::connect_timeout(
        &SocketAddr::from((Ipv4Addr::LOCALHOST, port)),
        Duration::from_millis(300),
    )
    .is_ok()
}

/// Stop the service: SIGTERM (POSIX, so it removes its token file), then kill after `grace`.
pub fn stop(child: &mut Child, grace: Duration) {
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }
    #[cfg(unix)]
    {
        let _ = Command::new("kill")
            .args(["-TERM", &child.id().to_string()])
            .status();
        let deadline = Instant::now() + grace;
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
    }
    #[cfg(not(unix))]
    let _ = grace;
    let _ = child.kill();
    let _ = child.wait();
}

/// GET a JSON document from the local service (loopback HTTP/1.1, token, no Origin).
pub async fn get_json(
    port: u16,
    path: &str,
    token: Option<&str>,
    timeout: Duration,
) -> Result<serde_json::Value, String> {
    request_json(hyper::Method::GET, port, path, token, None, timeout).await
}

/// POST a JSON body (no `Origin`; the service's guard treats the shell as a script client).
pub async fn post_json(
    port: u16,
    path: &str,
    token: Option<&str>,
    body: &serde_json::Value,
    timeout: Duration,
) -> Result<serde_json::Value, String> {
    request_json(hyper::Method::POST, port, path, token, Some(body), timeout).await
}

async fn request_json(
    method: hyper::Method,
    port: u16,
    path: &str,
    token: Option<&str>,
    body: Option<&serde_json::Value>,
    timeout: Duration,
) -> Result<serde_json::Value, String> {
    let fut = async {
        let stream = tokio::net::TcpStream::connect((Ipv4Addr::LOCALHOST, port))
            .await
            .map_err(|e| format!("service unreachable: {e}"))?;
        let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
            .await
            .map_err(|e| e.to_string())?;
        tokio::spawn(conn);
        let mut req = hyper::Request::builder()
            .method(method)
            .uri(path)
            .header(hyper::header::HOST, format!("127.0.0.1:{port}"))
            .header(hyper::header::ACCEPT, "application/json");
        if let Some(t) = token {
            req = req.header(hyper::header::AUTHORIZATION, format!("Bearer {t}"));
        }
        let payload = match body {
            Some(b) => {
                req = req.header(hyper::header::CONTENT_TYPE, "application/json");
                Bytes::from(serde_json::to_vec(b).map_err(|e| e.to_string())?)
            }
            None => Bytes::new(),
        };
        let resp = sender
            .send_request(req.body(Full::new(payload)).map_err(|e| e.to_string())?)
            .await
            .map_err(|e| e.to_string())?;
        let status = resp.status();
        let body = resp
            .into_body()
            .collect()
            .await
            .map_err(|e| e.to_string())?
            .to_bytes();
        if !status.is_success() {
            return Err(format!("service answered {status}"));
        }
        serde_json::from_slice(&body).map_err(|e| e.to_string())
    };
    tokio::time::timeout(timeout, fut)
        .await
        .map_err(|_| "service timed out".to_string())?
}

/// Mint a one-time IDE launch code (valid 300 s, single use; `docs/api.md`).
pub async fn launch_code(port: u16, token: &str) -> Result<String, String> {
    let v = post_json(
        port,
        "/api/auth/launch-code",
        Some(token),
        &serde_json::json!({}),
        Duration::from_secs(10),
    )
    .await?;
    v["code"]
        .as_str()
        .map(str::to_owned)
        .ok_or_else(|| "no launch code in the answer".into())
}

/// `GET /api/activity` body (see `aeroforge.service.activity`).
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Activity {
    pub busy: bool,
    pub active_jobs: Vec<ActiveJob>,
    pub dirty: bool,
    pub dirty_clients: Vec<DirtyClient>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct ActiveJob {
    pub id: String,
    pub kind: String,
    pub project: String,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct DirtyClient {
    pub client_id: String,
    pub detail: Option<String>,
}

/// What the install gate learned from the service.
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Gate {
    Idle,
    Busy {
        activity: Activity,
    },
    /// Unknown state counts as busy: never install blind.
    Unreachable {
        error: String,
    },
    /// No service is running (it failed to start, or the data guard stopped it): nothing to
    /// interrupt.
    NotRunning,
}

impl Gate {
    pub fn is_idle(&self) -> bool {
        matches!(self, Gate::Idle | Gate::NotRunning)
    }

    /// One line for the Updates window.
    pub fn describe(&self) -> String {
        match self {
            Gate::Idle | Gate::NotRunning => "nothing is running and nothing is unsaved".into(),
            Gate::Unreachable { error } => {
                format!("could not ask the AeroForge service whether work is running ({error})")
            }
            Gate::Busy { activity } => {
                let mut parts = Vec::new();
                if !activity.active_jobs.is_empty() {
                    let kinds: Vec<String> = activity
                        .active_jobs
                        .iter()
                        .map(|j| format!("{} in {}", j.kind, j.project))
                        .collect();
                    parts.push(format!(
                        "{} running job(s): {}",
                        kinds.len(),
                        kinds.join(", ")
                    ));
                }
                if activity.dirty {
                    parts.push("unsaved changes in the IDE".into());
                }
                parts.join("; ")
            }
        }
    }
}

/// Ask the service what an install would interrupt.
pub async fn gate(port: u16, token: Option<&str>) -> Gate {
    let Some(token) = token else {
        return Gate::NotRunning;
    };
    match get_json(port, "/api/activity", Some(token), Duration::from_secs(5)).await {
        Ok(v) => match serde_json::from_value::<Activity>(v) {
            Ok(a) if a.busy || a.dirty || !a.active_jobs.is_empty() => Gate::Busy { activity: a },
            Ok(_) => Gate::Idle,
            Err(e) => Gate::Unreachable {
                error: format!("unexpected activity response: {e}"),
            },
        },
        Err(e) => Gate::Unreachable { error: e },
    }
}

/// The one rule for installing: only when nothing would be interrupted **and** the user
/// confirmed. Every install path goes through this function.
pub fn may_install(gate: &Gate, user_confirmed: bool) -> bool {
    user_confirmed && gate.is_idle()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn components_are_seeded_once_per_bundle_and_version() {
        let dir = tempfile::tempdir().unwrap();
        let bundle = dir.path().join("components.tar");
        let state = dir.path().join("state");
        let m = components_marker(&state, &bundle, "1.0.0");
        assert!(
            !components_seed_needed(&bundle, &m),
            "no bundle: nothing to do"
        );
        std::fs::write(&bundle, b"tar").unwrap();
        let m = components_marker(&state, &bundle, "1.0.0");
        assert!(components_seed_needed(&bundle, &m));
        std::fs::create_dir_all(&state).unwrap();
        std::fs::write(&m, b"").unwrap();
        assert!(!components_seed_needed(&bundle, &m));
        assert_ne!(
            m,
            components_marker(&state, &bundle, "1.1.0"),
            "a new version seeds again"
        );
    }

    #[test]
    fn tools_bundled_first_then_the_users_folder() {
        let d = tempfile::tempdir().unwrap();
        let rt = d.path().join("runtime");
        let python = if cfg!(windows) {
            rt.join("python.exe")
        } else {
            rt.join("bin").join("python3")
        };
        let data = d.path().join("data");
        assert_eq!(choose_tools(&python, &data), None);
        std::fs::create_dir_all(data.join("tools").join("bin")).unwrap();
        assert_eq!(choose_tools(&python, &data), Some(data.join("tools")));
        std::fs::create_dir_all(rt.join("tools").join("bin")).unwrap();
        assert_eq!(choose_tools(&python, &data), Some(rt.join("tools")));
    }

    #[test]
    fn launch_codes_never_reach_the_log() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("service.log");
        let banner = "AeroForge API on http://127.0.0.1:47610\n\
            Open the web IDE with this link (single use, valid 300 s; it holds a launch code, not the token):\n  \
            http://127.0.0.1:47610/#launch=AbC_dEf-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ012\n\
            INFO:     127.0.0.1:50000 - \"POST /api/auth/exchange HTTP/1.1\" 200 OK\n";
        copy_without_launch_codes(banner.as_bytes(), std::fs::File::create(&path).unwrap());
        let log = std::fs::read_to_string(&path).unwrap();
        assert!(!log.contains("launch="), "{log}");
        assert!(!log.contains("AbC_dEf"));
        assert!(log.contains("POST /api/auth/exchange HTTP/1.1\" 200"));
        assert!(log.contains("AeroForge API on http://127.0.0.1:47610"));
    }

    fn busy(jobs: usize, dirty: bool) -> Gate {
        Gate::Busy {
            activity: Activity {
                busy: true,
                active_jobs: (0..jobs)
                    .map(|i| ActiveJob {
                        id: format!("j{i}"),
                        kind: "run".into(),
                        project: "p".into(),
                    })
                    .collect(),
                dirty,
                dirty_clients: vec![],
            },
        }
    }

    #[test]
    fn install_requires_idle_and_confirmation() {
        assert!(may_install(&Gate::Idle, true));
        assert!(may_install(&Gate::NotRunning, true));
        assert!(
            !may_install(&Gate::Idle, false),
            "never without the user's confirmation"
        );
        assert!(!may_install(&busy(1, false), true), "never during a job");
        assert!(
            !may_install(&busy(0, true), true),
            "never with unsaved work"
        );
        assert!(
            !may_install(&Gate::Unreachable { error: "x".into() }, true),
            "never blind"
        );
    }

    #[test]
    fn describes_what_would_be_interrupted() {
        let d = busy(2, true).describe();
        assert!(
            d.contains("2 running job(s)") && d.contains("unsaved changes"),
            "{d}"
        );
    }

    #[test]
    fn gate_against_a_fake_service() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let port = listener.local_addr().unwrap().port();
            let body = r#"{"busy":true,"active_jobs":[{"id":"a","kind":"report","project":"p","created":"t","progress":{}}],"dirty":false,"dirty_clients":[],"client_ttl_s":120.0}"#;
            let server = tokio::spawn(async move {
                let (mut s, _) = listener.accept().await.unwrap();
                let mut buf = vec![0u8; 4096];
                let n = s.read(&mut buf).await.unwrap();
                let req = String::from_utf8_lossy(&buf[..n]).to_string();
                let resp = format!(
                    "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {}\r\n\r\n{body}",
                    body.len()
                );
                s.write_all(resp.as_bytes()).await.unwrap();
                req
            });
            let g = gate(port, Some("tok")).await;
            let req = server.await.unwrap().to_ascii_lowercase();
            assert!(req.starts_with("get /api/activity http/1.1"), "{req}");
            assert!(req.contains("authorization: bearer tok"));
            assert!(req.contains(&format!("host: 127.0.0.1:{port}")));
            assert!(!req.contains("origin:"), "the shell is a non-browser client");
            assert!(matches!(g, Gate::Busy { .. }));
            // nothing listening → unreachable, which blocks installs
            drop(g);
            let g = gate(1, Some("tok")).await;
            assert!(matches!(g, Gate::Unreachable { .. }));
            assert_eq!(gate(port, None).await, Gate::NotRunning);
        });
    }
}
