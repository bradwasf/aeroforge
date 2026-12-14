//! Independent verification: the updater's offer rule against node-semver.
//!
//! Reference: `validation/reference/semver/precedence_node_semver.json`, 2,000 SemVer 2.0.0
//! version pairs (including the §11 precedence example) with the precedence that node-semver
//! 6.3.2 computes, written by `validation/scripts/gen_semver_oracle.mjs`.
//!
//! Rule under test (docs/design/desktop-updater.md §3.5): the comparator is strict "greater
//! than" (never a downgrade or a reinstall, build metadata ignored), and the stable channel never
//! offers a pre-release. Tolerance: 0 disagreements.

use aeroforge_desktop::settings::Channel;
use aeroforge_desktop::updater::offered;

#[test]
fn offered_agrees_with_node_semver_on_every_reference_pair() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../validation/reference/semver/precedence_node_semver.json"
    );
    let text = std::fs::read_to_string(path).expect("reference data");
    let doc: serde_json::Value = serde_json::from_str(&text).expect("reference JSON");
    let rows = doc["rows"].as_array().expect("rows");
    assert!(
        rows.len() >= 1000,
        "too few reference pairs: {}",
        rows.len()
    );
    let mut bad = Vec::new();
    for r in rows {
        let cur = r["current"].as_str().unwrap();
        let rem = r["remote"].as_str().unwrap();
        let newer = r["cmp"].as_i64().unwrap() > 0;
        let pre = r["remote_prerelease"].as_bool().unwrap();
        let c = semver::Version::parse(cur).unwrap_or_else(|e| panic!("{cur}: {e}"));
        let m = semver::Version::parse(rem).unwrap_or_else(|e| panic!("{rem}: {e}"));
        let beta = offered(&c, &m, Channel::Beta);
        let stable = offered(&c, &m, Channel::Stable);
        if beta != newer || stable != (newer && !pre) {
            bad.push(format!(
                "{cur} -> {rem}: beta {beta} (want {newer}), stable {stable} (want {})",
                newer && !pre
            ));
        }
    }
    assert!(
        bad.is_empty(),
        "{} disagreements with node-semver:\n{}",
        bad.len(),
        bad.join("\n")
    );
}
