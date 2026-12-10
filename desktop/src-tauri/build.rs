//! Build script: Tauri codegen plus the updater public-key gate (docs/design/desktop-updater.md §3.4).
//!
//! * Release profile without `throwaway-test-key`: the key must come from
//!   `desktop/updater/pubkey.txt` and be a valid production key; otherwise the build FAILS.
//! * Any profile with `throwaway-test-key`: the key must come from `AEROFORGE_TEST_UPDATER_PUBKEY`
//!   and carry the test marker; otherwise the build FAILS.
//! * Debug profile without the feature (`cargo test`, `cargo clippy`, `tauri dev`): a valid
//!   production key is embedded if present; if absent the binary is built with the updater
//!   disabled (it says so at run time). A present but invalid key still fails the build.
//!
//! The chosen key and its kind reach the crate as `AEROFORGE_UPDATER_PUBKEY` and
//! `AEROFORGE_UPDATER_KEY_KIND` (`production`, `test` or `none`).

#[path = "src/pubkey.rs"]
#[allow(dead_code)]
mod pubkey;

use std::path::PathBuf;

fn fail(msg: &str) -> ! {
    // cargo shows build-script stderr on failure
    eprintln!("\nerror: AeroForge updater key check failed: {msg}\n");
    std::process::exit(1);
}

fn main() {
    let manifest_dir = PathBuf::from(std::env::var("CARGO_MANIFEST_DIR").unwrap());
    let key_file = manifest_dir.join("../updater/pubkey.txt");
    println!("cargo:rerun-if-changed={}", key_file.display());
    println!("cargo:rerun-if-changed=../updater");
    println!("cargo:rerun-if-env-changed=AEROFORGE_TEST_UPDATER_PUBKEY");

    let test_build = std::env::var_os("CARGO_FEATURE_THROWAWAY_TEST_KEY").is_some();
    let release = std::env::var("PROFILE").as_deref() == Ok("release");

    let (key, kind) = if test_build {
        let key = std::env::var("AEROFORGE_TEST_UPDATER_PUBKEY").unwrap_or_default();
        if let Some(why) = pubkey::refusal(&key, true) {
            fail(&format!(
                "feature throwaway-test-key needs AEROFORGE_TEST_UPDATER_PUBKEY set to a throwaway \
                 test key: {why}"
            ));
        }
        (key.trim().to_string(), "test")
    } else {
        let key = std::fs::read_to_string(&key_file).unwrap_or_default();
        match pubkey::refusal(&key, false) {
            None => (key.trim().to_string(), "production"),
            Some(_) if key.trim().is_empty() && !release => (String::new(), "none"),
            Some(why) => fail(&format!(
                "{why}.\nRelease builds embed the production key from {} (written by the \
                 maintainer, see docs/release/key-management.md). It is never generated or \
                 committed by CI or by agents.",
                key_file.display()
            )),
        }
    };
    println!("cargo:rustc-env=AEROFORGE_UPDATER_PUBKEY={key}");
    println!("cargo:rustc-env=AEROFORGE_UPDATER_KEY_KIND={kind}");

    let attrs =
        tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(&[
            "updates_state",
            "updates_check",
            "updates_download",
            "updates_request_install",
            "updates_confirm_install",
            "updates_cancel_install",
            "updates_set_auto_check",
            "updates_set_channel",
            "updates_open_releases",
            "data_backups",
            "data_restore",
            "components_status",
        ]));
    tauri_build::try_build(attrs).expect("tauri-build failed");
}
