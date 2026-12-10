//! Independent verification, round 2 (validation/reports/desktop-verification.md §3.1 A, B):
//! the sidecar environment allow-list (DV-8) beyond the implementer's cases, and the bound of
//! `service::stop` (O-9). Expectations were committed before these tests ran. Facts that are
//! observations (not defects) say so in their names.

use std::ffi::OsString;
use std::time::{Duration, Instant};

use aeroforge_desktop::service;

fn env_of(pairs: &[(&str, &str)], key_var: Option<&str>) -> Vec<String> {
    let parent = pairs
        .iter()
        .map(|(k, v)| (OsString::from(k), OsString::from(v)));
    let mut names: Vec<String> = service::sidecar_env(parent, key_var)
        .into_iter()
        .map(|(k, _)| k.into_string().unwrap())
        .collect();
    names.sort();
    names
}

#[test]
fn verify_dv8_secrets_loaders_and_python_variables_never_reach_the_sidecar() {
    let dropped = [
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "NPM_TOKEN",
        "TAURI_SIGNING_PRIVATE_KEY",
        "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
        "SSH_AUTH_SOCK",
        "PYTHONSTARTUP",
        "PythonPath",
        "pythonhome",
        "PYTHONUSERBASE",
        "DYLD_INSERT_LIBRARIES",
        "dyld_library_path",
        "LD_PRELOAD",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "otel_traces_exporter",
        "FASTAPI_OTEL_AUTO_CONFIGURE",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "NODE_OPTIONS",
        "BROWSER",
    ];
    let pairs: Vec<(&str, &str)> = dropped.iter().map(|n| (*n, "x")).collect();
    assert_eq!(env_of(&pairs, None), Vec::<String>::new());
    // the assistant key variable configured in the home passes, but never a denied name
    assert_eq!(
        env_of(
            &[("MY_LLM_KEY", "k"), ("PYTHON_KEY", "k")],
            Some("MY_LLM_KEY")
        ),
        vec!["MY_LLM_KEY".to_string()]
    );
    assert_eq!(
        env_of(&[("PYTHON_KEY", "k")], Some("PYTHON_KEY")),
        Vec::<String>::new()
    );
}

#[test]
fn verify_observation_every_api_key_variable_reaches_the_sidecar_and_its_solvers() {
    // Observation (privacy, not telemetry): any `*_API_KEY` passes, so every such secret in the
    // user's environment (e.g. other providers' keys) is visible to the service and to every
    // solver process it starts, although the assistant needs at most one.
    let got = env_of(
        &[
            ("OPENAI_API_KEY", "a"),
            ("SOME_VENDOR_API_KEY", "b"),
            ("HOME", "/h"),
        ],
        None,
    );
    assert_eq!(got, vec!["HOME", "OPENAI_API_KEY", "SOME_VENDOR_API_KEY"]);
}

#[cfg(unix)]
#[test]
fn verify_o9_stop_is_bounded_when_the_service_ignores_both_eof_and_sigterm() {
    use std::os::unix::process::ExitStatusExt as _;
    use std::process::{Command, Stdio};
    // ignores SIGTERM and never reads its stdin (so the pipe's end-of-file changes nothing)
    let mut c = Command::new("/bin/sh")
        .args(["-c", "trap '' TERM; while :; do sleep 0.1; done"])
        .stdin(Stdio::piped())
        .spawn()
        .unwrap();
    std::thread::sleep(Duration::from_millis(300));
    let grace = Duration::from_millis(1500);
    let t = Instant::now();
    service::stop(&mut c, grace);
    let took = t.elapsed();
    assert_eq!(
        c.wait().unwrap().signal(),
        Some(9),
        "killed after the grace"
    );
    assert!(
        took >= grace && took <= grace + Duration::from_millis(500),
        "{took:?}"
    );
}

#[test]
fn verify_o3_stop_grace_exceeds_the_server_bound_by_at_least_five_seconds() {
    assert_eq!(service::SERVER_SHUTDOWN_GRACE, Duration::from_secs(10));
    assert!(service::STOP_GRACE >= service::SERVER_SHUTDOWN_GRACE + Duration::from_secs(5));
    // and the Python side's forced-exit bound after the parent is gone is the same 10 s
    let pw = std::fs::read_to_string(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../python/aeroforge/server/parent_watch.py"),
    )
    .unwrap();
    assert!(
        pw.contains("PARENT_GONE_GRACE_S = 10.0"),
        "parent_watch grace drifted"
    );
}

/// DV-18 (code review; Windows only, cannot run here). Release builds use the GUI subsystem
/// (`main.rs`: `windows_subsystem = "windows"`), so the shell has no console. Every
/// `python.exe` it starts (`Sidecar::python_cmd`: datastore migrate, the service, component
/// import) is a console program started with default creation flags, so Windows gives each
/// one a NEW, VISIBLE console window. Closing the service's window sends it CTRL_CLOSE, which
/// ends it without the cleanup and without the shell's drain. Fix: `CommandExt::creation_flags`
/// with `CREATE_NO_WINDOW` (0x0800_0000) on Windows. Minimal reproducer: the source sets no
/// creation flags anywhere.
#[test]
#[ignore = "defect DV-18 (Medium, Windows, pre-existing, code review): python.exe is started \
            without CREATE_NO_WINDOW, so a GUI-subsystem shell opens a visible console window \
            per Python process; closing it kills the service ungracefully"]
fn verify_dv18_windows_sidecar_is_started_without_a_console_window() {
    let src = std::fs::read_to_string(
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/service.rs"),
    )
    .unwrap();
    assert!(
        src.contains("creation_flags") && src.contains("0x0800_0000")
            || src.contains("CREATE_NO_WINDOW"),
        "no CREATE_NO_WINDOW for the sidecar on Windows"
    );
}
