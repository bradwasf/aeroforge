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

use std::net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::time::{Duration, Instant};

use bytes::Bytes;
use http_body_util::{BodyExt as _, Full};
use hyper_util::rt::TokioIo;
use serde::{Deserialize, Serialize};

/// The port the desktop service prefers. When something else already listens there (a
/// development server, another program), the shell picks a free loopback port instead
/// ([`choose_port`]); the IDE window, the token file and every request follow the port in use.
pub const API_PORT: u16 = 47610;

/// Exit code of `python -m aeroforge.project.datastore` for a home newer than supported.
pub const EXIT_DOWNGRADE: i32 = 3;
/// `datastore migrate` and `aeroforge-server`: another process holds the home's lock.
pub const EXIT_HOME_IN_USE: i32 = 4;
/// `aeroforge-server`: another listener holds the port (`EXIT_PORT_IN_USE` in
/// `python/aeroforge/server/cli.py`). The shell then starts it again on another free port.
pub const EXIT_PORT_IN_USE: i32 = 5;
/// What `wait_token` reports when the service found its port taken (see [`EXIT_PORT_IN_USE`]).
pub const PORT_TAKEN: &str = "the port chosen for the AeroForge service was taken by another \
     program while it was starting";

/// Prefix of the stderr line `datastore migrate` prints for each heartbeat of a holder it waits
/// for (a restore or migration reporting progress; `WAITING_PREFIX` in
/// `python/aeroforge/project/datastore.py`). The rest of the line says what the holder does.
pub const DATASTORE_WAITING_PREFIX: &str = "aeroforge-datastore: waiting: ";

/// What the shell reports when the home is held by another process (O-8 wording kept).
pub const HOME_IN_USE: &str = "AeroForge is already running with this data folder: its data is \
     already in use by another AeroForge process. Switch to that window, or quit it and start \
     AeroForge again.";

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
    Ready {
        detail: String,
    },
    NewerThanSupported {
        message: String,
    },
    MigrationFailed {
        message: String,
        restored: bool,
    },
    /// Another process (an AeroForge service, or a data tool) holds the home's lock.
    InUse {
        message: String,
    },
    Error {
        message: String,
    },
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

/// Variables the sidecar may inherit (case-insensitive names). Everything else is dropped.
const ENV_ALLOW: &[&str] = &[
    // POSIX essentials
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TMPDIR",
    "TMP",
    "TEMP",
    "LANG",
    "LANGUAGE",
    "TZ",
    // the user's own TLS trust and proxy settings (the opt-in assistant's HTTPS requests)
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    // Windows essentials
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "USERNAME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "COMMONPROGRAMFILES",
    "SYSTEMDRIVE",
    "HOMEDRIVE",
    "HOMEPATH",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
];
/// Allowed name prefixes: locale, XDG base directories, AeroForge's own settings.
const ENV_ALLOW_PREFIX: &[&str] = &["LC_", "XDG_", "AEROFORGE_"];
/// Never passed, whatever the allow-list says (the assistant key name included).
const ENV_DENY_PREFIX: &[&str] = &["PYTHON", "OTEL_", "FASTAPI_OTEL", "DYLD_", "LD_"];

/// Whether the sidecar inherits variable `name`. `key_var` is the variable the opt-in AI
/// assistant's custom endpoint may read its API key from (`assistant.custom.api_key_env` in
/// the home's settings file, a managed-installation option; a key saved in Settings needs no
/// variable); names ending in `_API_KEY` pass too, so a key named after the service starts
/// still works.
pub fn env_allowed(name: &str, key_var: Option<&str>) -> bool {
    let up = name.to_ascii_uppercase();
    if ENV_DENY_PREFIX.iter().any(|p| up.starts_with(p)) {
        return false;
    }
    ENV_ALLOW.contains(&up.as_str())
        || ENV_ALLOW_PREFIX.iter().any(|p| up.starts_with(p))
        || up.ends_with("_API_KEY")
        || key_var == Some(name)
}

/// The sidecar's environment: the allow-listed subset of `parent`.
pub fn sidecar_env(
    parent: impl Iterator<Item = (std::ffi::OsString, std::ffi::OsString)>,
    key_var: Option<&str>,
) -> Vec<(std::ffi::OsString, std::ffi::OsString)> {
    parent
        .filter(|(k, _)| k.to_str().is_some_and(|k| env_allowed(k, key_var)))
        .collect()
}

/// The custom endpoint's `api_key_env` from `<home>/config.json`, if it is a plain variable
/// name: `assistant.custom.api_key_env` (the current layout), else the pre-migration
/// `assistant.api_key_env`, which the service still migrates on read.
fn assistant_key_var(home: &Path) -> Option<String> {
    let text = std::fs::read_to_string(home.join("config.json")).ok()?;
    let doc: serde_json::Value = serde_json::from_str(&text).ok()?;
    let assistant = doc.get("assistant")?;
    let name = assistant
        .get("custom")
        .and_then(|c| c.get("api_key_env"))
        .and_then(|v| v.as_str())
        .or_else(|| assistant.get("api_key_env").and_then(|v| v.as_str()))?;
    let valid = !name.is_empty()
        && name.len() <= 128
        && name
            .chars()
            .all(|c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == '_')
        && !name.starts_with(|c: char| c.is_ascii_digit());
    valid.then(|| name.to_string())
}

/// `CREATE_NO_WINDOW`: the child gets a console without a window (DV-18).
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Every child process of the shell starts here. On Windows the release shell is a GUI
/// program without a console (`main.rs`: `windows_subsystem = "windows"`), so a console
/// program it starts (`python.exe`: migration, the service, component import) would get a
/// new, visible console window, and closing that window would end the service without its
/// cleanup and without the shell's drain. `CREATE_NO_WINDOW` gives the child a console with
/// no window; the solvers the service starts inherit that hidden console, so they open none
/// either. No effect elsewhere.
pub fn command(program: impl AsRef<std::ffi::OsStr>) -> Command {
    #[allow(unused_mut)]
    let mut c = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt as _;
        c.creation_flags(CREATE_NO_WINDOW);
    }
    c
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
        let mut c = command(&self.python);
        // -I: isolated (ignore PYTHON* variables and the user site); the runtime is complete.
        // -B: never write bytecode: the installed bundle stays byte-identical (its signature,
        // read-only install locations, update integrity); the runtime ships precompiled .pyc.
        c.args(["-I", "-B"]);
        // An allow-listed environment (DV-8): no PYTHON*, no OTEL_*/FASTAPI_OTEL* (no
        // telemetry, docs/release/privacy.md), no loader injection; solver processes the
        // service starts inherit exactly this.
        let key_var = assistant_key_var(&self.home);
        c.env_clear();
        c.envs(sidecar_env(std::env::vars_os(), key_var.as_deref()));
        c.env("OTEL_SDK_DISABLED", "true");
        // bundled solvers first, else `<app data>/tools` (choose_tools); with neither, a user's
        // own AEROFORGE_TOOLS_DIR and PATH stay in effect
        if let Some(t) = &self.tools_dir {
            c.env("AEROFORGE_TOOLS_DIR", t);
        }
        c
    }

    /// Run the home migration with backup (downgrade guard included). Blocks. While it waits
    /// for another AeroForge process that reports progress on the home (a restore, issue
    /// #152), `on_waiting` gets each progress line ("restoring backup: 1200 of 20000 files").
    pub fn migrate_home(&self, on_waiting: &(dyn Fn(&str) + Sync)) -> HomeState {
        let child = self
            .python_cmd()
            .args([
                // UTF-8 stderr and stdout: under -I, PYTHONIOENCODING is ignored, and a Windows
                // pipe would otherwise get the ANSI code page (a home path such as
                // C:\Users\José would not even be encodable there)
                "-X",
                "utf8",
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
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn();
        let mut child = match child {
            Ok(c) => c,
            Err(e) => {
                return HomeState::Error {
                    message: format!("cannot run the service runtime: {e}"),
                };
            }
        };
        let stderr = child.stderr.take();
        let (out, stderr) = std::thread::scope(|s| {
            let reader = s.spawn(move || read_datastore_stderr(stderr, on_waiting));
            let out = child.wait_with_output(); // stdout only: stderr is the reader's
            (out, reader.join().unwrap_or_default())
        });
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
            Some(EXIT_HOME_IN_USE) => HomeState::InUse {
                message: home_in_use_message(&doc),
            },
            Some(1) if doc["error"] == "migration_failed" => HomeState::MigrationFailed {
                message: msg,
                restored: doc["restored"].as_bool().unwrap_or(false),
            },
            _ => HomeState::Error {
                message: if msg.is_empty() {
                    stderr.chars().take(2000).collect()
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
            .args(["-X", "utf8", "-m", "aeroforge.project.datastore", "--json"]) // see migrate_home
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

    /// Start `aeroforge-server` on 127.0.0.1:`port` (from [`choose_port`]). The receiver gets the service's ready
    /// lines, read from this child's own stdout pipe (`wait_token`).
    pub fn spawn(&self, log: &Path) -> std::io::Result<(Child, Receiver<String>)> {
        if port_in_use(self.port) {
            // `choose_port` found it free a moment ago: something took it since
            return Err(std::io::Error::new(
                std::io::ErrorKind::AddrInUse,
                PORT_TAKEN,
            ));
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
            .args(["--host-app", "desktop"])
            .arg("--ui-dir")
            .arg(&self.web_root)
            .arg("--ui-origin")
            .arg(self.origin())
            // The service exits with the shell even when the shell cannot stop it (SIGKILL,
            // crash): it watches this pipe, whose write end only the shell holds (in the
            // `Child`, never written), for end-of-file, plus its parent process as a fallback;
            // the shell states its PID so a shell that dies during start-up is noticed (DV-13).
            .arg("--exit-with-parent-pipe")
            .arg("--parent-pid")
            .arg(std::process::id().to_string())
            .stdin(Stdio::piped())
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
        let (tx, rx) = channel();
        if let Some(out) = child.stdout.take() {
            std::thread::spawn(move || copy_without_launch_codes(out, logf, Some(tx)));
        }
        Ok((child, rx))
    }

    /// Where the shell keeps the fallback port of the last start (its own state, next to the
    /// service's; nobody edits it).
    pub fn port_memory(&self) -> PathBuf {
        self.state_dir.join("desktop").join("fallback-port")
    }

    /// The fallback port of an earlier start, if one was kept and is still a sensible one.
    pub fn remembered_port(&self) -> Option<u16> {
        let text = std::fs::read_to_string(self.port_memory()).ok()?;
        let port: u16 = text.trim().parse().ok()?;
        valid_fallback(port, API_PORT).then_some(port)
    }

    /// Keep this sidecar's port as the fallback to try first next time (best effort: a start
    /// that cannot write it simply asks the system for a port again later).
    pub fn remember_port(&self) {
        if !valid_fallback(self.port, API_PORT) {
            return;
        }
        let path = self.port_memory();
        let Some(dir) = path.parent() else { return };
        if std::fs::create_dir_all(dir).is_err() {
            return;
        }
        let tmp = path.with_extension("tmp");
        if std::fs::write(&tmp, format!("{}\n", self.port)).is_ok() {
            let _ = std::fs::rename(&tmp, &path);
        }
    }

    /// The service's (and the IDE's) origin.
    pub fn origin(&self) -> String {
        format!("http://127.0.0.1:{}", self.port)
    }

    /// Wait until the service this shell started (`child`, whose stdout feeds `ready`) says it
    /// is ready, and return its token (DV-31). The ready line names the service's PID and the
    /// SHA-256 of its token; the shell takes the token file only when the line came from its
    /// own child and the file holds that token, so it never adopts another process's service
    /// or token, even if one replaced the file in a race.
    pub fn wait_token(
        &self,
        child: &mut Child,
        ready: &Receiver<String>,
        timeout: Duration,
    ) -> Result<String, String> {
        let deadline = Instant::now() + timeout;
        loop {
            let line = match ready.recv_timeout(Duration::from_millis(100)) {
                Ok(line) => Some(line),
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => None,
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    std::thread::sleep(Duration::from_millis(100)); // stdout closed
                    None
                }
            };
            if let Some(line) = line {
                return match parse_ready(&line) {
                    Some((pid, digest)) if pid == child.id() => {
                        let t = std::fs::read_to_string(self.token_file()).unwrap_or_default();
                        let t = t.trim().to_string();
                        if !t.is_empty() && token_digest(&t) == digest {
                            Ok(t)
                        } else {
                            Err(format!(
                                "the AeroForge service's token file does not hold its token \
                                 (another process wrote it). {HOME_IN_USE}"
                            ))
                        }
                    }
                    _ => Err(format!(
                        "unexpected start-up line from the AeroForge service: {line}"
                    )),
                };
            }
            if let Ok(Some(status)) = child.try_wait() {
                return Err(if status.code() == Some(EXIT_HOME_IN_USE) {
                    HOME_IN_USE.into()
                } else if status.code() == Some(EXIT_PORT_IN_USE) {
                    PORT_TAKEN.into()
                } else {
                    format!("the AeroForge service exited during start-up ({status})")
                });
            }
            if Instant::now() > deadline {
                return Err("the AeroForge service did not start in time".into());
            }
        }
    }
}

/// All of `datastore`'s stderr, calling `on_waiting` with the rest of each
/// [`DATASTORE_WAITING_PREFIX`] line as it arrives. Read to the end whatever the bytes are:
/// each line is split on `\n` and decoded lossily, so a line that is not UTF-8 never stops
/// the reading (a stopped reader would close the pipe and break the datastore's next write).
fn read_datastore_stderr<R: std::io::Read>(
    stderr: Option<R>,
    on_waiting: &(dyn Fn(&str) + Sync),
) -> String {
    use std::io::BufRead as _;
    let mut all = String::new();
    let Some(e) = stderr else {
        return all;
    };
    let mut r = std::io::BufReader::new(e);
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match r.read_until(b'\n', &mut buf) {
            Ok(0) => break,
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break, // the pipe itself failed: nothing more can come
        }
        let text = String::from_utf8_lossy(&buf);
        let line = text.trim_end_matches(['\n', '\r']);
        if let Some(rest) = line.strip_prefix(DATASTORE_WAITING_PREFIX) {
            on_waiting(rest);
        }
        all.push_str(line);
        all.push('\n');
    }
    all
}

/// The message for `datastore`'s `home_in_use`: [`HOME_IN_USE`], or, when the holder reported
/// its work (a restore or migration, issue #152), what it was doing and whether it stopped.
pub fn home_in_use_message(doc: &serde_json::Value) -> String {
    let a = &doc["activity"];
    let Some(progress) = a["progress"].as_str() else {
        return HOME_IN_USE.into();
    };
    if a["state"] == "stale" {
        format!(
            "Another AeroForge process holds this data folder and stopped making progress \
             ({progress}). If it does not finish, end it, then start AeroForge again."
        )
    } else {
        format!(
            "Another AeroForge process is still working on this data folder ({progress}). \
             Start AeroForge again when it has finished."
        )
    }
}

/// Prefix of the service's ready line (`ready_line` in `python/aeroforge/server/cli.py`).
const READY_PREFIX: &str = "aeroforge-server: ready ";

/// `aeroforge-server: ready pid=<pid> token-sha256=<16 hex>` -> (pid, digest).
fn parse_ready(line: &str) -> Option<(u32, String)> {
    let rest = line.trim_end().strip_prefix(READY_PREFIX)?;
    let (pid, digest) = rest.split_once(' ')?;
    let pid = pid.strip_prefix("pid=")?.parse().ok()?;
    let digest = digest.strip_prefix("token-sha256=")?;
    (digest.len() == 16 && digest.bytes().all(|b| b.is_ascii_hexdigit()))
        .then(|| (pid, digest.to_ascii_lowercase()))
}

/// The first 16 hex digits of the token's SHA-256, as the ready line gives them.
fn token_digest(token: &str) -> String {
    crate::settings::sha256_hex(token.as_bytes())[..16].to_string()
}

/// Copy the service's stdout to `log`, dropping lines that carry a launch code; ready lines
/// also go to `ready`.
fn copy_without_launch_codes(
    out: impl std::io::Read,
    mut log: std::fs::File,
    ready: Option<Sender<String>>,
) {
    use std::io::{BufRead as _, Write as _};
    for line in std::io::BufReader::new(out).lines() {
        let Ok(line) = line else { break };
        if line.starts_with(READY_PREFIX)
            && let Some(tx) = &ready
        {
            let _ = tx.send(line.clone());
        }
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

/// The port to start the service on: `preferred` when it is free on 127.0.0.1, else a free
/// loopback port the system assigns. Only 127.0.0.1 is ever bound. Free means nothing accepts
/// connections there and this process can bind it. The port is released again at once and the
/// service binds it itself, refusing a port another socket really listens on
/// (`aeroforge.server.cli`, exit [`EXIT_PORT_IN_USE`]); if another program takes it in between,
/// the shell starts the service again on a new port (lib.rs `start_service`). `None` only when
/// the system gives no port at all.
pub fn choose_port(preferred: u16) -> Option<u16> {
    choose_port_from(preferred, None, &[])
}

/// [`choose_port`] with the fallback port of an earlier start (`remembered`) tried before a new
/// one, never returning a port in `avoid` (ports a failed start already tried).
pub fn choose_port_from(preferred: u16, remembered: Option<u16>, avoid: &[u16]) -> Option<u16> {
    if preferred != 0 && !avoid.contains(&preferred) && port_free(preferred) {
        return Some(preferred);
    }
    if let Some(p) = remembered.filter(|&p| valid_fallback(p, preferred))
        && !avoid.contains(&p)
        && port_free(p)
    {
        return Some(p);
    }
    for _ in 0..16 {
        let port = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
            .and_then(|l| l.local_addr())
            .ok()?
            .port();
        if port != 0 && port != preferred && !avoid.contains(&port) && !port_in_use(port) {
            return Some(port);
        }
    }
    None
}

/// A port worth remembering as a fallback: not the preferred one, and not a privileged port.
fn valid_fallback(port: u16, preferred: u16) -> bool {
    port >= 1024 && port != preferred
}

/// True when nothing listens on 127.0.0.1:`port` and this process could bind it.
pub fn port_free(port: u16) -> bool {
    !port_in_use(port) && TcpListener::bind((Ipv4Addr::LOCALHOST, port)).is_ok()
}

/// True while `child` (the service this shell started) has not exited. Checked before the
/// token is sent to its port: once it exited, another program may hold that port.
pub fn child_running(child: Option<&mut Child>) -> bool {
    matches!(child.map(|c| c.try_wait()), Some(Ok(None)))
}

/// True when something accepts TCP connections on 127.0.0.1:`port`.
pub fn port_in_use(port: u16) -> bool {
    TcpStream::connect_timeout(
        &SocketAddr::from((Ipv4Addr::LOCALHOST, port)),
        Duration::from_millis(300),
    )
    .is_ok()
}

/// The server's own shutdown bound: at SIGTERM it waits at most this long for open HTTP
/// requests and WebSockets (uvicorn `timeout_graceful_shutdown`), then runs its cleanup
/// (removes the token file) and exits. Contract: equals `SHUTDOWN_GRACE_S` in
/// `python/aeroforge/server/cli.py`; the test `stop_grace_matches_the_server_contract` reads
/// that file and fails if the two drift apart.
pub const SERVER_SHUTDOWN_GRACE: Duration = Duration::from_secs(10);
/// Extra time after the server's bound for its cleanup and interpreter exit.
pub const STOP_MARGIN: Duration = Duration::from_secs(5);
/// How long the shell waits after SIGTERM before it kills the service (O3): the server's bound
/// plus a margin, so a request held open at shutdown never makes the kill land first.
pub const STOP_GRACE: Duration = SERVER_SHUTDOWN_GRACE.saturating_add(STOP_MARGIN);
const _: () = assert!(STOP_GRACE.as_secs() >= SERVER_SHUTDOWN_GRACE.as_secs() + 5);

/// Stop the service gracefully, then kill it after `grace`. Closing its stdin pipe asks it to
/// shut down on every platform (`--exit-with-parent-pipe`); on POSIX it also gets SIGTERM.
/// Either way it runs its cleanup (token, launch-link and origin files). A normal stop passes
/// [`STOP_GRACE`].
pub fn stop(child: &mut Child, grace: Duration) {
    drop(child.stdin.take());
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }
    #[cfg(unix)]
    let _ = command("kill")
        .args(["-TERM", &child.id().to_string()])
        .status();
    let deadline = Instant::now() + grace;
    while Instant::now() < deadline {
        if let Ok(Some(_)) = child.try_wait() {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// Resolves when the operating system asks the shell to terminate: SIGTERM, SIGINT or SIGHUP
/// on macOS and Linux; Ctrl-C, Ctrl-Break, close, logoff or shutdown on Windows (console
/// events). Returns the signal's name. Never resolves if the handlers cannot be installed.
pub async fn termination_signal() -> &'static str {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{SignalKind, signal};
        let (Ok(mut t), Ok(mut i), Ok(mut h)) = (
            signal(SignalKind::terminate()),
            signal(SignalKind::interrupt()),
            signal(SignalKind::hangup()),
        ) else {
            return std::future::pending().await;
        };
        tokio::select! {
            _ = t.recv() => "SIGTERM",
            _ = i.recv() => "SIGINT",
            _ = h.recv() => "SIGHUP",
        }
    }
    #[cfg(windows)]
    {
        use tokio::signal::windows::{ctrl_break, ctrl_c, ctrl_close, ctrl_logoff, ctrl_shutdown};
        let (Ok(mut c), Ok(mut b), Ok(mut cl), Ok(mut lo), Ok(mut sd)) = (
            ctrl_c(),
            ctrl_break(),
            ctrl_close(),
            ctrl_logoff(),
            ctrl_shutdown(),
        ) else {
            return std::future::pending().await;
        };
        tokio::select! {
            _ = c.recv() => "CTRL_C",
            _ = b.recv() => "CTRL_BREAK",
            _ = cl.recv() => "CTRL_CLOSE",
            _ = lo.recv() => "CTRL_LOGOFF",
            _ = sd.recv() => "CTRL_SHUTDOWN",
        }
    }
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
    gate_from(get_json(port, "/api/activity", Some(token), Duration::from_secs(5)).await)
}

/// `POST /api/activity/drain` (P-1): the service refuses new runs (`on`) or accepts them
/// again, and answers its activity *after* the change. A run is either visible in that answer
/// or refused, so an idle answer means nothing can start before the service is stopped. The
/// service lets a drain lapse after 60 s.
pub async fn drain(port: u16, token: Option<&str>, on: bool) -> Gate {
    let Some(token) = token else {
        return Gate::NotRunning;
    };
    let body = serde_json::json!({ "draining": on });
    gate_from(
        post_json(
            port,
            "/api/activity/drain",
            Some(token),
            &body,
            Duration::from_secs(5),
        )
        .await,
    )
}

fn gate_from(answer: Result<serde_json::Value, String>) -> Gate {
    match answer {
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

    /// DV-32/DV-33: `src` with every comment and the contents of every string and character
    /// literal replaced by spaces (newlines kept, so line numbers hold): what remains is code.
    /// Raw strings (`r#"…"#`, `br`, `cr`), byte and C strings, escapes, nested block comments,
    /// lifetimes and labels (`'a`, `'r#a`) and raw identifiers (`r#x`) are told apart.
    fn mask_rust(src: &str) -> String {
        let c: Vec<char> = src.chars().collect();
        let n = c.len();
        let ident = |x: char| x.is_alphanumeric() || x == '_';
        let blank = |out: &mut String, x: char| out.push(if x == '\n' { '\n' } else { ' ' });
        let mut out = String::with_capacity(src.len());
        let mut i = 0;
        while i < n {
            let ch = c[i];
            let next = c.get(i + 1).copied();
            if ch == '/' && next == Some('/') {
                while i < n && c[i] != '\n' {
                    blank(&mut out, c[i]);
                    i += 1;
                }
            } else if ch == '/' && next == Some('*') {
                let mut depth = 0usize;
                while i < n {
                    if c[i] == '/' && c.get(i + 1) == Some(&'*') {
                        depth += 1;
                        out.push_str("  ");
                        i += 2;
                    } else if c[i] == '*' && c.get(i + 1) == Some(&'/') {
                        depth -= 1;
                        out.push_str("  ");
                        i += 2;
                        if depth == 0 {
                            break;
                        }
                    } else {
                        blank(&mut out, c[i]);
                        i += 1;
                    }
                }
            } else if ch == '"' {
                out.push('"');
                i += 1;
                while i < n {
                    if c[i] == '\\' {
                        blank(&mut out, c[i]);
                        if i + 1 < n {
                            blank(&mut out, c[i + 1]);
                        }
                        i += 2;
                    } else if c[i] == '"' {
                        out.push('"');
                        i += 1;
                        break;
                    } else {
                        blank(&mut out, c[i]);
                        i += 1;
                    }
                }
            } else if ch == '\'' {
                out.push('\'');
                i += 1;
                if next == Some('\\') {
                    while i < n && c[i] != '\'' {
                        blank(&mut out, c[i]);
                        i += if c[i] == '\\' && i + 1 < n {
                            blank(&mut out, c[i + 1]);
                            2
                        } else {
                            1
                        };
                    }
                    if i < n {
                        out.push('\'');
                        i += 1;
                    }
                } else if next.is_some() && c.get(i + 1) == Some(&'\'') {
                    blank(&mut out, c[i]);
                    out.push('\'');
                    i += 2;
                } else {
                    if c.get(i) == Some(&'r') && c.get(i + 1) == Some(&'#') {
                        out.push_str("r#");
                        i += 2;
                    }
                    while i < n && ident(c[i]) {
                        out.push(c[i]);
                        i += 1;
                    }
                }
            } else if ident(ch) {
                let start = i;
                while i < n && ident(c[i]) {
                    i += 1;
                }
                let word: String = c[start..i].iter().collect();
                out.push_str(&word);
                let raw = matches!(word.as_str(), "r" | "br" | "cr");
                let mut j = i;
                while raw && c.get(j) == Some(&'#') {
                    j += 1;
                }
                if raw && c.get(j) == Some(&'"') {
                    let hashes = j - i;
                    for _ in 0..=hashes {
                        out.push(c[i]);
                        i += 1;
                    }
                    while i < n {
                        if c[i] == '"' && (1..=hashes).all(|h| c.get(i + h) == Some(&'#')) {
                            out.push('"');
                            out.push_str(&"#".repeat(hashes));
                            i += 1 + hashes;
                            break;
                        }
                        blank(&mut out, c[i]);
                        i += 1;
                    }
                } else if word == "r" && j == i + 1 && c.get(j).is_some_and(|&x| ident(x)) {
                    out.push('#');
                    i += 1;
                    while i < n && ident(c[i]) {
                        out.push(c[i]);
                        i += 1;
                    }
                }
            } else {
                out.push(ch);
                i += 1;
            }
        }
        out
    }

    /// DV-33: masked code (`mask_rust`) without its `#[cfg(test)]` modules: each `#[cfg(test)]
    /// [pub[(…)]] mod name { … }` (braces matched) or `… mod name;` is replaced by spaces, wherever
    /// it is, so code after a test module is still checked.
    fn strip_test_modules(masked: &str) -> String {
        let c: Vec<char> = masked.chars().collect();
        let n = c.len();
        let at = |j: usize, w: &str| w.chars().enumerate().all(|(k, x)| c.get(j + k) == Some(&x));
        let ident = |x: char| x.is_alphanumeric() || x == '_';
        let ws = |mut j: usize| {
            while j < n && c[j].is_whitespace() {
                j += 1;
            }
            j
        };
        let mut out = c.clone();
        let mut i = 0;
        while i < n {
            if !at(i, "#[cfg(test)]") {
                i += 1;
                continue;
            }
            let mut j = ws(i + "#[cfg(test)]".len());
            if at(j, "pub") && !c.get(j + 3).is_some_and(|&x| ident(x)) {
                j += 3;
                if c.get(j) == Some(&'(') {
                    while j < n && c[j] != ')' {
                        j += 1;
                    }
                    j += 1;
                }
                j = ws(j);
            }
            if !(at(j, "mod") && c.get(j + 3).is_some_and(|x| x.is_whitespace())) {
                i += 1;
                continue;
            }
            j = ws(j + 3);
            while j < n && ident(c[j]) {
                j += 1;
            }
            j = ws(j);
            let end = match c.get(j) {
                Some(';') => j + 1,
                Some('{') => {
                    let mut depth = 0usize;
                    let mut k = j;
                    while k < n {
                        if c[k] == '{' {
                            depth += 1;
                        } else if c[k] == '}' {
                            depth -= 1;
                            if depth == 0 {
                                break;
                            }
                        }
                        k += 1;
                    }
                    (k + 1).min(n)
                }
                _ => {
                    i += 1;
                    continue;
                }
            };
            for x in &mut out[i..end] {
                if *x != '\n' {
                    *x = ' ';
                }
            }
            i = end;
        }
        out.into_iter().collect()
    }

    /// DV-18/DV-23/DV-32/DV-33: the lines of `file`'s non-test code that could start a process
    /// other than through [`command`]. Comments and literal contents are masked (`mask_rust`)
    /// and test modules cut out (`strip_test_modules`) first. Then: DV-18's own rule
    /// (`Command::new(`), any mention of the `Command` type outside the four allowed lines in
    /// `service.rs`, any alias (`Command as X`, `process as p`), a glob or `self` import of
    /// `std::process`, and the other spawn APIs.
    fn spawn_offenders(file: &str, code: &str) -> Vec<String> {
        const ALLOWED: [&str; 4] = [
            "use std::process::{Child, Command, Stdio};",
            "pub fn command(program: impl AsRef<std::ffi::OsStr>) -> Command {",
            "let mut c = Command::new(program);",
            "fn python_cmd(&self) -> Command {",
        ];
        const DENIED: [&str; 7] = [
            "Command as",
            "process as",
            "process::*",
            "process::{self",
            "tokio::process",
            "async_process",
            "duct::",
        ];
        let ident = |c: char| c.is_alphanumeric() || c == '_';
        let text = strip_test_modules(&mask_rust(code));
        let mut out = Vec::new();
        for (i, raw) in text.lines().enumerate() {
            let line = raw.trim();
            let names_command = line.match_indices("Command").any(|(k, w)| {
                !line[..k].chars().next_back().is_some_and(ident)
                    && !line[k + w.len()..].chars().next().is_some_and(ident)
            });
            // DV-18's own rule
            let spawns = line.contains("Command::new(") || line.contains("process::Command::new");
            let allowed = file == "service.rs" && ALLOWED.contains(&line);
            if ((names_command || spawns) && !allowed) || DENIED.iter().any(|d| line.contains(d)) {
                out.push(format!("{file}:{}: {line}", i + 1));
            }
        }
        out
    }

    /// DV-23: a spawn through an aliased or glob import, a type alias, another spawn API, or the
    /// allowed line copied into another file is flagged.
    #[test]
    fn an_aliased_or_indirect_spawn_is_flagged() {
        for code in [
            "use std::process::Command as Proc;\nlet _ = Proc::new(\"cmd\");",
            "use std::process::{Child, Command as C};",
            "use std::process as p;\nlet _ = p::Command::new(\"x\");",
            "use std::process::*;",
            "use std::process::{self};",
            "type P = std::process::Command;",
            "let _ = std::process::Command::new(\"x\");",
            "let _ = tokio::process::Command::new(\"x\");",
            "let _ = Command::new(\"x\");",
        ] {
            for file in ["lib.rs", "service.rs"] {
                assert!(!spawn_offenders(file, code).is_empty(), "{file}: {code}");
            }
        }
        let own = "let mut c = Command::new(program); // the one allowed spawn";
        assert!(spawn_offenders("service.rs", own).is_empty());
        assert!(!spawn_offenders("lib.rs", own).is_empty());
        let unrelated = "use std::os::windows::process::CommandExt as _; // Commands: none";
        assert!(spawn_offenders("lib.rs", unrelated).is_empty());
    }

    /// DV-18: no child process of the shell is started other than through [`command`]
    /// (non-test code of every source file, sub-directories included: DV-33).
    #[test]
    fn every_child_process_starts_without_a_console_window() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut dirs = vec![root.clone()];
        let mut offenders = Vec::new();
        while let Some(dir) = dirs.pop() {
            for entry in std::fs::read_dir(&dir).unwrap() {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    dirs.push(path);
                    continue;
                }
                if path.extension().is_none_or(|e| e != "rs") {
                    continue;
                }
                let text = std::fs::read_to_string(&path).unwrap();
                let rel = path.strip_prefix(&root).unwrap().to_string_lossy();
                offenders.extend(spawn_offenders(&rel.replace('\\', "/"), &text));
            }
        }
        assert!(
            offenders.is_empty(),
            "use service::command(): {offenders:#?}"
        );
        assert_eq!(CREATE_NO_WINDOW, 0x0800_0000);
    }

    /// DV-32/DV-33: `//` inside a string, a spawn after the test module, a test-module marker
    /// inside a string, and a test module itself (not flagged) on the whole-file guard.
    #[test]
    fn the_guard_reads_code_not_text() {
        let spawn = "pub fn f() {\n    let _ = std::process::Command::new(\"x\");\n}\n";
        let tests = "#[cfg(test)]\nmod tests {\n    fn t() { let _ = std::process::Command::new(\"t\"); }\n}\n";
        for code in [
            "pub fn f() {\n    let _ = (\"//\", std::process::Command::new(\"x\"));\n}\n"
                .to_string(),
            format!("{tests}{spawn}"),
            format!("pub const S: &str = \"\n#[cfg(test)]\nmod tests\";\n{spawn}{tests}"),
            format!("pub const S: &str = r#\"/* \"#;\n{spawn}"),
            format!("fn g<'r>(x: &'r str) -> &'r str {{ x }}\n{spawn}"),
        ] {
            assert!(!spawn_offenders("x/mod.rs", &code).is_empty(), "{code}");
        }
        assert!(spawn_offenders("lib.rs", tests).is_empty());
        let in_text =
            "// std::process::Command::new(\"x\")\npub const D: &str = \"Command::new(\";\n";
        assert!(spawn_offenders("lib.rs", in_text).is_empty());
        assert_eq!(
            mask_rust("a /* b /* c */ d */ \"e\\\"f\" 'g' '\\'' 'h br#\"i\"# r#j"),
            "a                   \"    \" ' ' '  ' 'h br#\" \"# r#j"
        );
    }

    /// DV-18 on Windows: a child started through [`command`] has no console window. Not run
    /// on macOS/Linux (cfg(windows)); written for the Windows CI/lifecycle.
    #[cfg(windows)]
    #[test]
    fn a_child_on_windows_has_no_console_window() {
        let ps = "$t = Add-Type -Name W -Namespace N -PassThru -MemberDefinition \
                  '[DllImport(\"kernel32.dll\")] public static extern System.IntPtr GetConsoleWindow();'; \
                  [Console]::Out.Write([int64]$t::GetConsoleWindow())";
        let out = command("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-Command", ps])
            .stdin(Stdio::null())
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert_eq!(
            String::from_utf8_lossy(&out.stdout).trim(),
            "0",
            "the child has a console window"
        );
    }

    /// `SHUTDOWN_GRACE_S = <n>` in the server CLI, if the server defines a bound.
    fn server_shutdown_grace_s(cli: &str) -> Option<u64> {
        cli.lines().find_map(|l| {
            let v = l.trim().strip_prefix("SHUTDOWN_GRACE_S")?.trim_start();
            v.strip_prefix('=')?.split('#').next()?.trim().parse().ok()
        })
    }

    #[test]
    fn stop_grace_matches_the_server_contract() {
        let cli = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../python/aeroforge/server/cli.py"),
        )
        .expect("server CLI source");
        assert_eq!(
            server_shutdown_grace_s("SHUTDOWN_GRACE_S = 12  # s"),
            Some(12)
        );
        assert!(STOP_GRACE >= SERVER_SHUTDOWN_GRACE + Duration::from_secs(5));
        match server_shutdown_grace_s(&cli) {
            Some(n) => {
                assert_eq!(
                    Duration::from_secs(n),
                    SERVER_SHUTDOWN_GRACE,
                    "server SHUTDOWN_GRACE_S changed: update SERVER_SHUTDOWN_GRACE"
                );
                assert!(cli.contains("timeout_graceful_shutdown=SHUTDOWN_GRACE_S"));
            }
            // Before the server bound lands (feat/web), nothing may set a different one.
            None => assert!(!cli.contains("timeout_graceful_shutdown")),
        }
    }

    /// The waiting line and the `home_in_use` activity the shell reads match the datastore's.
    #[test]
    fn datastore_waiting_line_and_activity_match_the_datastore() {
        let ds = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../python/aeroforge/project/datastore.py"),
        )
        .expect("datastore source");
        assert!(ds.contains(&format!(
            "\nWAITING_PREFIX = \"{DATASTORE_WAITING_PREFIX}\"\n"
        )));
        assert!(ds.contains("\"activity\": e.activity"));
        let lock = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../../python/aeroforge/service/home_lock.py"),
        )
        .expect("home lock source");
        assert!(lock.contains("\"progress\": describe(d)") && lock.contains("\"state\": state"));
        assert!(lock.contains("watch.record(\"stale\")"));
    }

    #[test]
    fn home_in_use_says_what_a_reporting_holder_does() {
        assert_eq!(
            home_in_use_message(&serde_json::json!({"error": "home_in_use"})),
            HOME_IN_USE
        );
        assert_eq!(
            home_in_use_message(&serde_json::json!({"activity": null})),
            HOME_IN_USE
        );
        let p = "restoring backup: 1200 of 20000 files";
        let running = home_in_use_message(
            &serde_json::json!({"activity": {"progress": p, "state": "running"}}),
        );
        assert!(
            running.contains(p) && running.contains("when it has finished"),
            "{running}"
        );
        let stale = home_in_use_message(
            &serde_json::json!({"activity": {"progress": p, "state": "stale"}}),
        );
        assert!(
            stale.contains(p) && stale.contains("stopped making progress"),
            "{stale}"
        );
    }

    #[cfg(unix)]
    #[test]
    fn datastore_waiting_lines_reach_the_callback_and_stderr_is_kept() {
        let mut c = Command::new("/bin/sh")
            .args([
                "-c",
                "echo 'aeroforge-datastore: waiting for the home' >&2; \
                 echo 'aeroforge-datastore: waiting: restoring backup: 1 of 2 files' >&2; \
                 echo other >&2",
            ])
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let seen = std::sync::Mutex::new(Vec::new());
        let all = read_datastore_stderr(c.stderr.take(), &|l: &str| {
            seen.lock().unwrap().push(l.to_string())
        });
        c.wait().unwrap();
        assert_eq!(
            *seen.lock().unwrap(),
            vec!["restoring backup: 1 of 2 files".to_string()]
        );
        assert!(all.contains("other\n") && all.contains("waiting for the home"));
    }

    /// A line that is not UTF-8 (a Windows pipe in the ANSI code page) never stops the reading.
    #[test]
    fn datastore_stderr_is_read_past_bytes_that_are_not_utf8() {
        let mut bytes = b"aeroforge-datastore: waiting for the home C:\\Users\\Jos".to_vec();
        bytes.extend_from_slice(&[0xe9, 0xff, 0xfe]); // cp1252 'é', then invalid bytes
        bytes.extend_from_slice(b" (PID 1)\r\n");
        bytes
            .extend_from_slice(b"aeroforge-datastore: waiting: restoring backup: 1 of 2 files\r\n");
        bytes.extend_from_slice(&[0x80, b'\n']);
        bytes.extend_from_slice(b"aeroforge-datastore: waiting: restoring backup: 2 of 2 files");
        let seen = std::sync::Mutex::new(Vec::new());
        let all = read_datastore_stderr(Some(&bytes[..]), &|l: &str| {
            seen.lock().unwrap().push(l.to_string())
        });
        assert_eq!(
            *seen.lock().unwrap(),
            vec![
                "restoring backup: 1 of 2 files".to_string(),
                "restoring backup: 2 of 2 files".to_string()
            ]
        );
        assert!(
            all.contains("Jos\u{fffd}") && all.contains("(PID 1)\n"),
            "{all}"
        );
        assert_eq!(all.lines().count(), 4);
    }

    /// Both datastore commands run Python with UTF-8 standard streams.
    #[test]
    fn datastore_commands_use_utf8_streams() {
        let src = include_str!("service.rs");
        let body = |name: &str| {
            let start = src.find(&format!("pub fn {name}(")).unwrap();
            src[start..].split("\n    }\n").next().unwrap().to_string()
        };
        for name in ["migrate_home", "datastore"] {
            let b = body(name);
            assert!(b.contains("\"-X\"") && b.contains("\"utf8\""), "{name}");
        }
    }

    /// The exit codes the shell reads match the server's.
    #[test]
    fn exit_codes_match_the_server_contract() {
        let cli = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../python/aeroforge/server/cli.py"),
        )
        .expect("server CLI source");
        assert!(cli.contains(&format!("\nEXIT_HOME_IN_USE = {EXIT_HOME_IN_USE}\n")));
        assert!(cli.contains(&format!("\nEXIT_PORT_IN_USE = {EXIT_PORT_IN_USE}\n")));
        assert!(cli.contains("sys.exit(EXIT_PORT_IN_USE)"));
    }

    /// A free preferred port is kept; a taken one (anything listening on 127.0.0.1, or a port
    /// this process cannot bind) gives way to another free loopback port.
    #[test]
    fn the_preferred_port_is_kept_when_free_and_replaced_when_taken() {
        // Other tests bind ephemeral ports at the same time, so a port released here may be
        // taken again before the next line: each property is checked on a few fresh ports.
        let fresh = || {
            TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
                .unwrap()
                .local_addr()
                .unwrap()
                .port()
        };
        // a free preferred port is kept
        let free = (0..20)
            .map(|_| fresh())
            .find(|&p| choose_port(p) == Some(p))
            .expect("a free preferred port is kept");

        let held = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let taken = held.local_addr().unwrap().port();
        assert!(port_in_use(taken) && !port_free(taken));
        // a held one never is: another, non-zero port comes back, which the service could bind
        // on loopback (unless a concurrent test took it in the meantime)
        let mut other = 0;
        let mut bound_once = false;
        for _ in 0..20 {
            other = choose_port(taken).expect("a free port");
            assert!(other != taken && other != 0, "{other}");
            if let Ok(bound) = TcpListener::bind((Ipv4Addr::LOCALHOST, other)) {
                assert_eq!(bound.local_addr().unwrap().ip(), Ipv4Addr::LOCALHOST);
                bound_once = true;
                break;
            }
        }
        assert!(bound_once, "the fallback port could be bound");

        // ports a failed start already tried are never offered again
        let next = choose_port_from(free, None, &[free, other]).expect("a free port");
        assert!(next != free && next != other && next != 0);
        // port 0 is never "preferred": the system picks one
        assert_ne!(choose_port(0), Some(0));
        drop(held);
    }

    /// The service found its port taken (exit 5): `wait_token` says so, so the shell can try
    /// another port; other exits are not mistaken for it.
    #[test]
    fn a_taken_port_is_reported_apart_from_other_start_failures() {
        let dir = tempfile::tempdir().unwrap();
        let sc = sidecar_in(dir.path());
        let (_tx, rx) = channel::<String>();
        let mut taken = exiting_child(EXIT_PORT_IN_USE);
        assert_eq!(
            sc.wait_token(&mut taken, &rx, Duration::from_secs(20))
                .unwrap_err(),
            PORT_TAKEN
        );
        let mut other = exiting_child(1);
        assert_ne!(
            sc.wait_token(&mut other, &rx, Duration::from_secs(20))
                .unwrap_err(),
            PORT_TAKEN
        );
    }

    /// A fallback port that worked before is tried first when the preferred one is taken, so
    /// the IDE keeps its origin; a remembered port that is taken, privileged or the preferred one
    /// is skipped.
    #[test]
    fn a_remembered_fallback_port_is_tried_first() {
        let held = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let taken = held.local_addr().unwrap().port();
        // a port that was free a moment ago; a concurrent test may take it, so retry a little
        let kept = (0..20).find_map(|_| {
            let p = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))
                .unwrap()
                .local_addr()
                .unwrap()
                .port();
            (choose_port_from(taken, Some(p), &[]) == Some(p)).then_some(p)
        });
        assert!(kept.is_some(), "the remembered port is used when free");
        // taken remembered port: another free one
        let busy = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let busy_port = busy.local_addr().unwrap().port();
        let got = choose_port_from(taken, Some(busy_port), &[]).unwrap();
        assert!(got != busy_port && got != taken);
        // never a privileged or the preferred port from memory
        assert_ne!(choose_port_from(taken, Some(80), &[]), Some(80));
        assert_ne!(choose_port_from(taken, Some(taken), &[]), Some(taken));
        // a remembered port already tried by this start is skipped too
        let k = kept.unwrap();
        assert_ne!(choose_port_from(taken, Some(k), &[k]), Some(k));
        drop((held, busy));
    }

    #[test]
    fn the_fallback_port_is_kept_in_the_shells_own_state() {
        let dir = tempfile::tempdir().unwrap();
        let sc = sidecar_in(dir.path());
        assert_eq!(sc.remembered_port(), None);
        let fallback = Sidecar {
            port: 51234,
            ..sidecar_in(dir.path())
        };
        fallback.remember_port();
        assert_eq!(sc.remembered_port(), Some(51234));
        assert!(sc.port_memory().starts_with(dir.path().join("state")));
        // the preferred port is never remembered as a fallback, nor is junk read back
        Sidecar {
            port: API_PORT,
            ..sidecar_in(dir.path())
        }
        .remember_port();
        assert_eq!(sc.remembered_port(), Some(51234));
        for junk in ["", "abc", "80", "70000", "47610"] {
            std::fs::write(sc.port_memory(), junk).unwrap();
            assert_eq!(sc.remembered_port(), None, "{junk}");
        }
    }

    #[test]
    fn a_service_that_exited_is_not_running() {
        assert!(!child_running(None));
        let mut c = exiting_child(0); // on POSIX it runs about a second, then exits
        if cfg!(unix) {
            assert!(child_running(Some(&mut c)));
        }
        let _ = c.wait();
        assert!(!child_running(Some(&mut c)));
    }

    /// The sidecar's origin, token file and `--ui-origin` all follow the port it was given.
    #[test]
    fn the_origin_and_token_file_follow_the_chosen_port() {
        let dir = tempfile::tempdir().unwrap();
        let sc = Sidecar {
            port: 51234,
            ..sidecar_in(dir.path())
        };
        assert_eq!(sc.origin(), "http://127.0.0.1:51234");
        assert!(sc.token_file().ends_with("server/api-token-51234"));
    }

    #[cfg(unix)]
    fn sh(script: &str) -> Child {
        let c = Command::new("/bin/sh")
            .args(["-c", script])
            .stdin(Stdio::null())
            .spawn()
            .unwrap();
        std::thread::sleep(Duration::from_millis(300)); // let the trap be installed
        c
    }

    #[cfg(unix)]
    #[test]
    fn stop_waits_for_a_service_that_shuts_down_within_the_grace() {
        use std::os::unix::process::ExitStatusExt as _;
        // Like the server holding a request open: it exits by itself 1.5 s after SIGTERM.
        let mut c = sh("trap 'sleep 1.5; exit 7' TERM; while :; do sleep 0.1; done");
        let t = Instant::now();
        stop(&mut c, Duration::from_secs(4));
        let st = c.wait().unwrap();
        assert_eq!(
            (st.code(), st.signal()),
            (Some(7), None),
            "was killed: {st:?}"
        );
        assert!(t.elapsed() >= Duration::from_millis(1400));
    }

    #[cfg(unix)]
    #[test]
    fn stop_closes_the_pipe_first_so_the_service_can_exit_on_its_own() {
        // ignores SIGTERM (inherited by `cat`), so only the end of its stdin can end it
        let mut c = Command::new("/bin/sh")
            .args(["-c", "trap '' TERM; cat >/dev/null; exit 5"])
            .stdin(Stdio::piped())
            .spawn()
            .unwrap();
        std::thread::sleep(Duration::from_millis(300));
        stop(&mut c, Duration::from_secs(5));
        assert_eq!(c.wait().unwrap().code(), Some(5));
    }

    #[cfg(unix)]
    #[test]
    fn a_termination_signal_is_caught_not_fatal() {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let got = rt.block_on(async {
            let sig = tokio::spawn(termination_signal());
            tokio::time::sleep(Duration::from_millis(300)).await; // handlers installed
            Command::new("kill")
                .args(["-HUP", &std::process::id().to_string()])
                .status()
                .unwrap();
            tokio::time::timeout(Duration::from_secs(5), sig).await
        });
        assert_eq!(got.unwrap().unwrap(), "SIGHUP");
    }

    #[cfg(unix)]
    #[test]
    fn stop_kills_a_service_that_outlives_the_grace() {
        use std::os::unix::process::ExitStatusExt as _;
        let mut c = sh("trap '' TERM; while :; do sleep 0.1; done");
        let t = Instant::now();
        stop(&mut c, Duration::from_millis(500));
        assert_eq!(c.wait().unwrap().signal(), Some(9));
        assert!(t.elapsed() < Duration::from_secs(3));
    }

    #[test]
    fn sidecar_env_is_allow_listed() {
        let os = |a: &str, b: &str| (std::ffi::OsString::from(a), std::ffi::OsString::from(b));
        let parent = vec![
            os("PATH", "/usr/bin"),
            os("HOME", "/Users/u"),
            os("LC_ALL", "C"),
            os("PYTHONSTARTUP", "/tmp/evil.py"),
            os("PYTHONPATH", "/x"),
            os("PYTHONWARNINGS", "error"),
            os("OTEL_EXPORTER_OTLP_ENDPOINT", "https://x"),
            os("FASTAPI_OTEL_AUTO_CONFIGURE", "true"),
            os("DYLD_INSERT_LIBRARIES", "/tmp/x.dylib"),
            os("LD_PRELOAD", "/tmp/x.so"),
            os("AWS_SECRET_ACCESS_KEY", "s"),
            os("MY_LLM_KEY", "k"),
            os("OPENAI_API_KEY", "k"),
            os("AEROFORGE_TOOLS_DIR", "/t"),
            os("SystemRoot", "C:\\Windows"),
        ];
        let names: Vec<String> = sidecar_env(parent.clone().into_iter(), None)
            .into_iter()
            .map(|(k, _)| k.into_string().unwrap())
            .collect();
        assert_eq!(
            names,
            [
                "PATH",
                "HOME",
                "LC_ALL",
                "OPENAI_API_KEY",
                "AEROFORGE_TOOLS_DIR",
                "SystemRoot"
            ]
        );
        let with_key = sidecar_env(parent.into_iter(), Some("MY_LLM_KEY"));
        assert!(with_key.iter().any(|(k, _)| k == "MY_LLM_KEY"));
        assert!(
            !env_allowed("PYTHONHOME", Some("PYTHONHOME")),
            "deny beats the key name"
        );
    }

    #[test]
    fn assistant_key_var_is_read_from_the_home_config() {
        let d = tempfile::tempdir().unwrap();
        assert_eq!(assistant_key_var(d.path()), None);
        std::fs::write(
            d.path().join("config.json"),
            r#"{"assistant": {"api_key_env": "MY_LLM_KEY"}}"#,
        )
        .unwrap();
        assert_eq!(assistant_key_var(d.path()).as_deref(), Some("MY_LLM_KEY"));
        std::fs::write(
            d.path().join("config.json"),
            r#"{"assistant": {"api_key_env": "bad name"}}"#,
        )
        .unwrap();
        assert_eq!(assistant_key_var(d.path()), None);
        // the current layout (since the assistant settings migration): the custom endpoint's
        std::fs::write(
            d.path().join("config.json"),
            r#"{"assistant": {"custom": {"base_url": "http://127.0.0.1:8080/v1",
                "model": "m", "api_key_env": "LOCAL_LLM_TOKEN"}}}"#,
        )
        .unwrap();
        assert_eq!(
            assistant_key_var(d.path()).as_deref(),
            Some("LOCAL_LLM_TOKEN")
        );
        // the current layout wins over a leftover legacy key
        std::fs::write(
            d.path().join("config.json"),
            r#"{"assistant": {"api_key_env": "OLD_NAME",
                "custom": {"base_url": "http://x/v1", "model": "m", "api_key_env": "NEW_NAME"}}}"#,
        )
        .unwrap();
        assert_eq!(assistant_key_var(d.path()).as_deref(), Some("NEW_NAME"));
        // an invalid name in the current layout is refused, never passed through
        std::fs::write(
            d.path().join("config.json"),
            r#"{"assistant": {"custom": {"api_key_env": "bad name"}}}"#,
        )
        .unwrap();
        assert_eq!(assistant_key_var(d.path()), None);
        assert!(!env_allowed(
            "LOCAL_LLM_TOKEN",
            assistant_key_var(d.path()).as_deref()
        ));
    }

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
    fn ready_lines_are_parsed_strictly_and_match_the_python_digest() {
        // hashlib.sha256(b"tok-0123456789").hexdigest()[:16] (cli.py `ready_line`)
        assert_eq!(token_digest("tok-0123456789"), "7812536a87364710");
        let line = format!("{READY_PREFIX}pid=4242 token-sha256=7812536a87364710");
        assert_eq!(parse_ready(&line), Some((4242, "7812536a87364710".into())));
        for bad in [
            "aeroforge-server: ready pid=x token-sha256=7812536a87364710",
            "aeroforge-server: ready pid=1 token-sha256=abc",
            "aeroforge-server: ready pid=1 token-sha256=7812536a8736471z",
            "aeroforge-server: ready pid=1",
            "INFO: aeroforge-server: ready pid=1 token-sha256=7812536a87364710",
        ] {
            assert_eq!(parse_ready(bad), None, "{bad}");
        }
    }

    fn sidecar_in(dir: &Path) -> Sidecar {
        Sidecar {
            python: dir.join("python"),
            home: dir.join("home"),
            state_dir: dir.join("state"),
            home_backups: dir.join("backups"),
            port: 47999,
            app_version: "0.0.0".into(),
            web_root: dir.join("web"),
            tools_dir: None,
        }
    }

    fn exiting_child(code: i32) -> Child {
        let mut c = if cfg!(windows) {
            let mut c = Command::new("cmd");
            c.args(["/C", &format!("exit {code}")]);
            c
        } else {
            let mut c = Command::new("sh");
            c.args(["-c", &format!("sleep 1; exit {code}")]);
            c
        };
        c.stdin(Stdio::null())
            .stdout(Stdio::null())
            .spawn()
            .unwrap()
    }

    /// DV-31: the token is taken only from the shell's own child, and only if the token file
    /// holds the token that child announced; a held home is reported as "already in use".
    #[test]
    fn the_token_is_bound_to_the_shells_own_service() {
        let dir = tempfile::tempdir().unwrap();
        let sc = sidecar_in(dir.path());
        std::fs::create_dir_all(sc.token_file().parent().unwrap()).unwrap();
        let wait = |child: &mut Child, line: Option<String>| {
            let (tx, rx) = channel();
            if let Some(l) = line {
                tx.send(l).unwrap();
            }
            sc.wait_token(child, &rx, Duration::from_secs(20))
        };
        let mut child = exiting_child(0);
        let pid = child.id();
        let ready = |token: &str, pid: u32| {
            Some(format!(
                "{READY_PREFIX}pid={pid} token-sha256={}",
                token_digest(token)
            ))
        };
        std::fs::write(sc.token_file(), "tok-mine\n").unwrap();
        assert_eq!(
            wait(&mut child, ready("tok-mine", pid)).unwrap(),
            "tok-mine"
        );
        // another process's token in the file: refused, never adopted
        std::fs::write(sc.token_file(), "tok-other\n").unwrap();
        let e = wait(&mut child, ready("tok-mine", pid)).unwrap_err();
        assert!(e.contains("already in use") && !e.contains("tok-"), "{e}");
        // a ready line naming another process: refused
        assert!(wait(&mut child, ready("tok-other", pid + 1)).is_err());
        let _ = child.wait();
        // the service refused the held home (exit 4): reported as already in use
        let mut held = exiting_child(EXIT_HOME_IN_USE);
        assert_eq!(wait(&mut held, None).unwrap_err(), HOME_IN_USE);
        let mut failed = exiting_child(1);
        assert!(
            !wait(&mut failed, None)
                .unwrap_err()
                .contains("already in use")
        );
    }

    #[test]
    fn launch_codes_never_reach_the_log() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("service.log");
        let banner = "AeroForge API on http://127.0.0.1:47610\n\
            Open the web IDE with this link (single use, valid 300 s; it holds a launch code, not the token):\n  \
            http://127.0.0.1:47610/#launch=AbC_dEf-0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ012\n\
            INFO:     127.0.0.1:50000 - \"POST /api/auth/exchange HTTP/1.1\" 200 OK\n";
        copy_without_launch_codes(
            banner.as_bytes(),
            std::fs::File::create(&path).unwrap(),
            None,
        );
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

    #[test]
    fn drain_posts_and_reads_the_answer_after_the_change() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let port = listener.local_addr().unwrap().port();
            let body = r#"{"busy":false,"active_jobs":[],"dirty":false,"dirty_clients":[],"client_ttl_s":120.0,"draining":true}"#;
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
            let g = drain(port, Some("tok"), true).await;
            let req = server.await.unwrap();
            assert!(req.to_ascii_lowercase().starts_with("post /api/activity/drain http/1.1"), "{req}");
            assert!(req.ends_with(r#"{"draining":true}"#), "{req}");
            assert_eq!(g, Gate::Idle);
            // a service that cannot drain (or answer) never lets an install through
            assert!(!may_install(&drain(1, Some("tok"), true).await, true));
            assert_eq!(drain(port, None, true).await, Gate::NotRunning);
        });
    }
}
