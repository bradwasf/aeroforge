//! The local AeroForge service as a sidecar: data migration before start, spawn, token,
//! health, activity (for update deferral) and shutdown.
//!
//! The shell talks to the service like any non-browser client of `docs/api.md`: loopback
//! only, `Host: 127.0.0.1:<port>`, no `Origin`, `Authorization: Bearer <per-start token>`
//! read from the owner-only token file. The token is never logged and never given to any
//! webview other than through the IDE's own launch fragment.

use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body_util::{BodyExt as _, Empty};
use hyper_util::rt::TokioIo;
use serde::{Deserialize, Serialize};

pub const API_PORT: u16 = 47610;
pub const UI_PORT: u16 = 47611;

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
        c.arg("-I");
        c.env_remove("PYTHONPATH").env_remove("PYTHONHOME");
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
        self.python_cmd()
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
            .stdin(Stdio::null())
            .stdout(logf.try_clone()?)
            .stderr(logf)
            .spawn()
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
    let fut = async {
        let stream = tokio::net::TcpStream::connect((Ipv4Addr::LOCALHOST, port))
            .await
            .map_err(|e| format!("service unreachable: {e}"))?;
        let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
            .await
            .map_err(|e| e.to_string())?;
        tokio::spawn(conn);
        let mut req = hyper::Request::get(path)
            .header(hyper::header::HOST, format!("127.0.0.1:{port}"))
            .header(hyper::header::ACCEPT, "application/json");
        if let Some(t) = token {
            req = req.header(hyper::header::AUTHORIZATION, format!("Bearer {t}"));
        }
        let resp = sender
            .send_request(req.body(Empty::<Bytes>::new()).map_err(|e| e.to_string())?)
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
