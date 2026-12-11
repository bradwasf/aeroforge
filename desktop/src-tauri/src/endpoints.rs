//! Update endpoints per channel and the transport policy (docs/design/desktop-updater.md §3.5,
//! §3.6, §3.10). Distribution is GitHub Releases on `bradwasf/aeroforge` (D-050).
//!
//! * stable: `releases/latest/download/latest.json`. GitHub's "latest" release is the newest
//!   published non-prerelease, so this changes only when the maintainer publishes a draft.
//! * beta: the `channel-beta` pointer release, moved only by the maintainer
//!   (`desktop/scripts/promote-beta.sh`). Beta clients check stable too and take the higher
//!   version.
//!
//! The URLs carry no `{{current_version}}`/`{{target}}`/`{{arch}}`/`{{bundle_type}}`
//! variables and no query string, so the request reveals nothing about the installation.

use url::Url;

use crate::settings::Channel;

pub const REPO: &str = "bradwasf/aeroforge";
pub const STABLE_MANIFEST: &str =
    "https://github.com/bradwasf/aeroforge/releases/latest/download/latest.json";
pub const BETA_MANIFEST: &str =
    "https://github.com/bradwasf/aeroforge/releases/download/channel-beta/latest.json";
/// Manual-install path: the Releases page, opened in the user's browser.
pub const RELEASES_PAGE: &str = "https://github.com/bradwasf/aeroforge/releases";

/// Hosts the update check and download may contact (GitHub redirects downloads to its CDN).
pub const ALLOWED_HOSTS: &[&str] = &[
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
];

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum PolicyError {
    #[error("{0}: not a valid URL")]
    Invalid(String),
    #[error("{0}: update traffic must use https")]
    NotHttps(String),
    #[error("{0}: host is not an allowed update host")]
    Host(String),
    #[error("{0}: update URLs must not carry template variables or a query string")]
    Identifying(String),
}

/// Whether test-build endpoints (loopback only) are accepted. Release builds: never.
pub const fn loopback_allowed() -> bool {
    cfg!(feature = "throwaway-test-key")
}

fn host_allowed(url: &Url) -> bool {
    match url.host_str() {
        Some(h) if ALLOWED_HOSTS.contains(&h) => true,
        Some("127.0.0.1") | Some("localhost") | Some("[::1]") => loopback_allowed(),
        _ => false,
    }
}

/// Check one manifest or download URL against the policy.
pub fn check(url: &str) -> Result<Url, PolicyError> {
    if url.contains("{{") || url.contains("%7B%7B") {
        return Err(PolicyError::Identifying(url.into()));
    }
    let u = Url::parse(url).map_err(|_| PolicyError::Invalid(url.into()))?;
    if u.scheme() != "https" {
        return Err(PolicyError::NotHttps(url.into()));
    }
    if u.query().is_some() || !u.username().is_empty() || u.password().is_some() {
        return Err(PolicyError::Identifying(url.into()));
    }
    if !host_allowed(&u) {
        return Err(PolicyError::Host(url.into()));
    }
    Ok(u)
}

/// Redirect targets: https and an allowed host. Query strings are allowed here because GitHub
/// redirects asset downloads to its CDN with signed, short-lived query parameters.
pub fn redirect_allowed(url: &Url) -> bool {
    url.scheme() == "https"
        && url.username().is_empty()
        && url.password().is_none()
        && host_allowed(url)
}

/// Manifest URLs to check for a channel, in order. Test builds may override them with
/// `AEROFORGE_TEST_ENDPOINT_STABLE` / `AEROFORGE_TEST_ENDPOINT_BETA` (loopback https only).
pub fn manifests(channel: Channel) -> Vec<String> {
    let stable = test_override("AEROFORGE_TEST_ENDPOINT_STABLE").unwrap_or(STABLE_MANIFEST.into());
    match channel {
        Channel::Stable => vec![stable],
        Channel::Beta => vec![
            stable,
            test_override("AEROFORGE_TEST_ENDPOINT_BETA").unwrap_or(BETA_MANIFEST.into()),
        ],
    }
}

#[cfg(feature = "throwaway-test-key")]
fn test_override(var: &str) -> Option<String> {
    std::env::var(var).ok()
}

#[cfg(not(feature = "throwaway-test-key"))]
fn test_override(_var: &str) -> Option<String> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn production_manifests_pass_the_policy_and_identify_nothing() {
        for c in [Channel::Stable, Channel::Beta] {
            for m in manifests(c) {
                let u = check(&m).unwrap();
                assert_eq!(u.query(), None);
                assert!(!m.contains("{{"));
            }
        }
        assert_eq!(
            manifests(Channel::Stable),
            vec![STABLE_MANIFEST.to_string()]
        );
        assert_eq!(manifests(Channel::Beta).len(), 2);
    }

    /// D-050: distribution is GitHub Releases on this repository; the manifests are release
    /// assets in the URL form Tauri's updater uses with GitHub Releases.
    #[test]
    fn manifests_are_github_releases_assets_of_the_repository() {
        assert_eq!(REPO, "bradwasf/aeroforge");
        let base = format!("https://github.com/{REPO}/releases");
        assert_eq!(
            STABLE_MANIFEST,
            format!("{base}/latest/download/latest.json")
        );
        assert_eq!(
            BETA_MANIFEST,
            format!("{base}/download/channel-beta/latest.json")
        );
        assert_eq!(RELEASES_PAGE, base);
    }

    #[test]
    fn rejects_http_other_hosts_templates_and_queries() {
        assert!(matches!(
            check("http://github.com/bradwasf/aeroforge/releases/latest/download/latest.json"),
            Err(PolicyError::NotHttps(_))
        ));
        assert!(matches!(
            check("https://evil.example/latest.json"),
            Err(PolicyError::Host(_))
        ));
        assert!(matches!(
            check("https://github.com/x/{{current_version}}/latest.json"),
            Err(PolicyError::Identifying(_))
        ));
        assert!(matches!(
            check("https://github.com/x/latest.json?id=123"),
            Err(PolicyError::Identifying(_))
        ));
        assert!(matches!(
            check("https://u:p@github.com/x"),
            Err(PolicyError::Identifying(_))
        ));
        assert!(matches!(check("not a url"), Err(PolicyError::Invalid(_))));
        assert!(check("https://objects.githubusercontent.com/a/b").is_ok());
        let cdn = Url::parse("https://release-assets.githubusercontent.com/x?sig=abc").unwrap();
        assert!(redirect_allowed(&cdn));
        assert!(!redirect_allowed(
            &Url::parse("http://release-assets.githubusercontent.com/x").unwrap()
        ));
        assert!(!redirect_allowed(
            &Url::parse("https://evil.example/x").unwrap()
        ));
    }

    #[test]
    fn loopback_only_in_test_builds() {
        let r = check("https://127.0.0.1:8443/latest.json");
        if cfg!(feature = "throwaway-test-key") {
            assert!(r.is_ok());
        } else {
            assert!(matches!(r, Err(PolicyError::Host(_))));
        }
        assert!(matches!(
            check("http://127.0.0.1:8443/latest.json"),
            Err(PolicyError::NotHttps(_))
        ));
    }
}
