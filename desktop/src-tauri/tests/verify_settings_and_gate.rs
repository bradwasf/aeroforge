//! Independent verification of two desktop rules that had only implementer tests:
//!
//! * desktop settings store (docs/design/desktop-updater.md §3.7, test U4): an older file is
//!   backed up (backup bytes and manifest SHA-256 equal the original) before migrating; a
//!   failing step restores the original byte-identical and the session is read-only; a newer
//!   file is never written (byte-identical, defaults, read-only); a backup restores the
//!   pre-migration bytes; the backup folder names the UTC time, both versions and the app
//!   version.
//! * install gate (§3.8, test U7): the shell asks `GET /api/activity` with its token and no
//!   `Origin`; running jobs, `busy` or unsaved work (`dirty`) defer the install, as does an
//!   unreachable or malformed answer; only an idle answer plus the user's confirmation allows it.
//!
//! Expectations were committed before these tests ran. Synthetic migration chains only.

use std::io::{Read, Write};
use std::net::{Ipv4Addr, TcpListener};
use std::sync::mpsc;
use std::thread;

use aeroforge_desktop::service::{self, Gate};
use aeroforge_desktop::settings::{LoadState, Migration, Store};
use sha2::{Digest, Sha256};

fn sha(b: &[u8]) -> String {
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

fn noop(_: &mut serde_json::Value) -> Result<(), String> {
    Ok(())
}

fn boom(_: &mut serde_json::Value) -> Result<(), String> {
    Err("synthetic failure".into())
}

const V1: &[u8] =
    b"{\n  \"schema_version\": 1,\n  \"auto_check\": \"off\",\n  \"channel\": \"beta\"\n}\n";

#[test]
fn g3a_forward_migration_keeps_a_verified_backup_of_the_original() {
    let d = tempfile::tempdir().unwrap();
    let s = Store::new(d.path(), "9.8.7");
    std::fs::write(&s.path, V1).unwrap();
    let chain = [Migration {
        from: 1,
        description: "test",
        apply: noop,
    }];
    let l = s.load_with(&chain, 2);
    let LoadState::Migrated {
        from: 1,
        to: 2,
        backup,
    } = &l.state
    else {
        panic!("{:?}", l.state)
    };
    assert!(!l.read_only);
    let kept = std::fs::read(backup.join("desktop-settings.json")).unwrap();
    assert_eq!(kept, V1, "backup is not byte-identical to the original");
    let m: serde_json::Value =
        serde_json::from_slice(&std::fs::read(backup.join("manifest.json")).unwrap()).unwrap();
    assert_eq!(m["sha256"].as_str().unwrap(), sha(V1));
    let name = backup.file_name().unwrap().to_str().unwrap();
    // `<UTC YYYYMMDDTHHMMSSZ>-<from>-to-<to>-<app version>` (the code writes `v1-to-v2`)
    let (stamp, rest) = name.split_once('-').unwrap();
    assert!(
        stamp.len() == 16 && stamp.ends_with('Z') && stamp.as_bytes()[8] == b'T',
        "{name}"
    );
    assert!(rest.contains("1-to-") && rest.contains("2-9.8.7"), "{name}");
    let now: serde_json::Value = serde_json::from_slice(&std::fs::read(&s.path).unwrap()).unwrap();
    assert_eq!(now["schema_version"], 2);
    assert_eq!(now["channel"], "beta"); // user choices survive the migration
    // the backup restores the pre-migration bytes
    s.restore(name).unwrap();
    assert_eq!(std::fs::read(&s.path).unwrap(), V1);
}

#[test]
fn g3b_a_failing_step_restores_the_original_byte_identical_and_is_read_only() {
    let d = tempfile::tempdir().unwrap();
    let s = Store::new(d.path(), "9.8.7");
    std::fs::write(&s.path, V1).unwrap();
    let chain = [
        Migration {
            from: 1,
            description: "ok",
            apply: noop,
        },
        Migration {
            from: 2,
            description: "fails",
            apply: boom,
        },
    ];
    let l = s.load_with(&chain, 3);
    assert!(
        matches!(l.state, LoadState::MigrationFailed { .. }),
        "{:?}",
        l.state
    );
    assert!(l.read_only);
    assert_eq!(std::fs::read(&s.path).unwrap(), V1);
}

#[test]
fn g3c_a_newer_file_is_never_written_and_the_session_is_read_only_on_defaults() {
    let d = tempfile::tempdir().unwrap();
    let s = Store::new(d.path(), "9.8.7");
    let newer = b"{\"schema_version\": 7, \"auto_check\": \"on\", \"future\": 1}\n";
    std::fs::write(&s.path, newer).unwrap();
    let l = s.load_with(&[], 2);
    assert_eq!(
        l.state,
        LoadState::NewerThanSupported {
            found: 7,
            supported: 2
        }
    );
    assert!(l.read_only);
    assert_eq!(l.settings.schema_version, 2);
    assert_eq!(std::fs::read(&s.path).unwrap(), newer);
    assert!(!s.backups.exists() || std::fs::read_dir(&s.backups).unwrap().next().is_none());
}

/// A one-shot HTTP server answering `status` + `body`; sends back the request it received.
fn fake_service(status: &'static str, body: &'static str) -> (u16, mpsc::Receiver<String>) {
    let l = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    let port = l.local_addr().unwrap().port();
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let (mut c, _) = l.accept().unwrap();
        let mut buf = [0u8; 8192];
        let n = c.read(&mut buf).unwrap_or(0);
        let _ = tx.send(String::from_utf8_lossy(&buf[..n]).into_owned());
        let _ = write!(
            c,
            "HTTP/1.1 {status}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
            body.len()
        );
    });
    (port, rx)
}

fn ask(status: &'static str, body: &'static str) -> (Gate, String) {
    let (port, rx) = fake_service(status, body);
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let g = rt.block_on(service::gate(port, Some("tok-123")));
    (g, rx.recv().unwrap_or_default())
}

#[test]
fn g4_busy_dirty_or_unknown_activity_defers_and_only_idle_plus_confirmation_installs() {
    let idle = r#"{"busy":false,"active_jobs":[],"dirty":false,"dirty_clients":[]}"#;
    let cases: [(&str, &str, bool); 6] = [
        ("200 OK", idle, true),
        (
            "200 OK",
            r#"{"busy":true,"active_jobs":[],"dirty":false,"dirty_clients":[]}"#,
            false,
        ),
        (
            "200 OK",
            r#"{"busy":false,"active_jobs":[{"id":"r1","kind":"report","project":"p"}],"dirty":false,"dirty_clients":[]}"#,
            false,
        ),
        (
            "200 OK",
            r#"{"busy":false,"active_jobs":[],"dirty":true,"dirty_clients":[{"client_id":"abcdefgh","detail":"x","expires_in_s":100}]}"#,
            false,
        ),
        (
            "500 Internal Server Error",
            r#"{"error":{"code":"x"}}"#,
            false,
        ),
        ("200 OK", r#"{"unexpected":true}"#, false),
    ];
    for (status, body, installable) in cases {
        let (g, req) = ask(status, body);
        // a busy/job/dirty answer must be understood as Busy, not merely fail to parse
        let want_busy = status.starts_with("200") && body.contains("\"busy\"") && !installable;
        if want_busy {
            assert!(matches!(g, Gate::Busy { .. }), "{body}: {g:?}");
        }
        assert_eq!(
            service::may_install(&g, true),
            installable,
            "{status} {body}: {g:?}"
        );
        assert!(
            !service::may_install(&g, false),
            "installed without confirmation: {body}"
        );
        let lower = req.to_ascii_lowercase();
        assert!(lower.starts_with("get /api/activity "), "{req}");
        assert!(lower.contains("authorization: bearer tok-123"), "{req}");
        assert!(
            !lower.contains("\norigin:"),
            "the shell sent an Origin: {req}"
        );
    }
    // nothing listening: unreachable, which defers
    let port = {
        let l = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        l.local_addr().unwrap().port()
    };
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let g = rt.block_on(service::gate(port, Some("tok-123")));
    assert!(matches!(g, Gate::Unreachable { .. }), "{g:?}");
    assert!(!service::may_install(&g, true));
}
