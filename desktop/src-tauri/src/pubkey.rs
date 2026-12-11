//! Updater public-key validation, shared by `build.rs` (compile-time refusal) and the app
//! (run-time re-check). Standard library + `base64` only, because `build.rs` includes this
//! file with `#[path]`.
//!
//! The key is the string `tauri signer generate` writes to `<name>.key.pub`: base64 of the
//! two-line minisign public key text
//! (`untrusted comment: …\n<base64("Ed" || key id[8] || Ed25519 key[32])>`).
//! See `docs/design/desktop-updater.md` §3.4 and `docs/release/key-management.md`.

use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;

/// Marker that the lifecycle tests write into the untrusted comment of their throwaway keys.
/// A key carrying it is refused by release builds and required by test builds.
pub const TEST_KEY_MARKER: &str = "AEROFORGE THROWAWAY TEST KEY";

/// Text that marks a value as a placeholder rather than a real key (checked case-insensitively).
const PLACEHOLDER_MARKERS: &[&str] = &[
    "replace",
    "placeholder",
    "todo",
    "changeme",
    "change-me",
    "example",
    "your_",
    "your-",
    "insert",
    "dummy",
    "xxxx",
];
// (`xxxx`/`todo` could occur by chance in base64, which is why `validate` only searches text
// that failed to parse, and the decoded comment.)

/// Key ids of minisign keys that are published (Tauri updater plugin tests and docs). Anyone
/// may hold their secret halves, so they can never be production keys.
const PUBLISHED_KEY_IDS: &[&str] = &["A49EF4746FA6E6D7", "E7620F1842B4E81F"];

/// What a valid key is for.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KeyKind {
    /// No test marker: may be embedded in release builds.
    Production,
    /// Carries [`TEST_KEY_MARKER`]: only for `throwaway-test-key` builds.
    Test,
}

/// A key that passed [`validate`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ValidKey {
    pub kind: KeyKind,
    /// Minisign key id, upper-case hex (as printed by minisign, little-endian bytes reversed).
    pub key_id: String,
}

/// Why a key was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum KeyError {
    Missing,
    Placeholder(String),
    Malformed(String),
    WrongAlgorithm(String),
    Published(String),
}

impl std::fmt::Display for KeyError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Missing => write!(f, "no updater public key"),
            Self::Placeholder(m) => write!(f, "the updater public key is a placeholder ({m})"),
            Self::Malformed(m) => write!(f, "the updater public key is malformed: {m}"),
            Self::WrongAlgorithm(a) => {
                write!(
                    f,
                    "the updater public key uses algorithm {a:?}; Tauri needs Ed25519 (\"Ed\")"
                )
            }
            Self::Published(id) => write!(
                f,
                "the updater public key {id} is a published example/test key; generate your own"
            ),
        }
    }
}

fn placeholder_marker(text: &str) -> Option<&'static str> {
    let lower = text.to_ascii_lowercase();
    PLACEHOLDER_MARKERS
        .iter()
        .copied()
        .find(|m| lower.contains(m))
}

/// Validate a Tauri updater public key string (see the module docs for the format).
pub fn validate(raw: &str) -> Result<ValidKey, KeyError> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err(KeyError::Missing);
    }
    // Markers are looked for only in text that is not a well-formed key, never in the base64
    // of a real key, where four random characters could spell one.
    let not_a_key = |why: String| match placeholder_marker(raw) {
        Some(m) => KeyError::Placeholder(format!("contains {m:?}")),
        None => KeyError::Malformed(why),
    };
    let decoded = STANDARD
        .decode(raw)
        .map_err(|e| not_a_key(format!("not base64: {e}")))?;
    let text = String::from_utf8(decoded)
        .map_err(|_| not_a_key("decoded key is not UTF-8 text".into()))?;
    let mut lines = text.lines();
    let comment = lines
        .next()
        .ok_or_else(|| KeyError::Malformed("empty key text".into()))?;
    let Some(comment) = comment.strip_prefix("untrusted comment:") else {
        return Err(not_a_key("first line is not an untrusted comment".into()));
    };
    let key_line = lines
        .next()
        .ok_or_else(|| KeyError::Malformed("missing key line".into()))?
        .trim();
    if lines.any(|l| !l.trim().is_empty()) {
        return Err(KeyError::Malformed("unexpected extra lines".into()));
    }
    let bin = STANDARD
        .decode(key_line)
        .map_err(|e| KeyError::Malformed(format!("key line is not base64: {e}")))?;
    if bin.len() != 42 {
        return Err(KeyError::Malformed(format!(
            "key is {} bytes, expected 42",
            bin.len()
        )));
    }
    if &bin[0..2] != b"Ed" {
        return Err(KeyError::WrongAlgorithm(
            String::from_utf8_lossy(&bin[0..2]).into_owned(),
        ));
    }
    if bin[10..42].iter().all(|b| *b == 0) {
        return Err(KeyError::Placeholder("all-zero key".into()));
    }
    let key_id: String = bin[2..10]
        .iter()
        .rev()
        .map(|b| format!("{b:02X}"))
        .collect();
    if PUBLISHED_KEY_IDS.contains(&key_id.as_str()) {
        return Err(KeyError::Published(key_id));
    }
    let kind = if comment.contains(TEST_KEY_MARKER) {
        KeyKind::Test
    } else {
        if let Some(m) = placeholder_marker(comment) {
            return Err(KeyError::Placeholder(format!("comment contains {m:?}")));
        }
        KeyKind::Production
    };
    Ok(ValidKey { kind, key_id })
}

/// The policy for one build: release builds embed only production keys, test builds only
/// test keys. Returns a refusal message, or `None` when the key may be embedded.
pub fn refusal(raw: &str, test_build: bool) -> Option<String> {
    match validate(raw) {
        Err(e) => Some(e.to_string()),
        Ok(k) if test_build && k.kind != KeyKind::Test => Some(format!(
            "test builds (feature throwaway-test-key) accept only keys marked {TEST_KEY_MARKER:?}; \
             key {} is not one",
            k.key_id
        )),
        Ok(k) if !test_build && k.kind == KeyKind::Test => Some(format!(
            "key {} is a throwaway test key; release builds need the production key in \
             desktop/updater/pubkey.txt",
            k.key_id
        )),
        Ok(_) => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Encode a key file text the way Tauri writes `.key.pub` files.
    fn tauri_pub(comment: &str, alg: &[u8; 2], id: [u8; 8], key: [u8; 32]) -> String {
        let mut bin = Vec::new();
        bin.extend_from_slice(alg);
        bin.extend_from_slice(&id);
        bin.extend_from_slice(&key);
        STANDARD.encode(format!(
            "untrusted comment: {comment}\n{}\n",
            STANDARD.encode(bin)
        ))
    }

    const ID: [u8; 8] = [1, 2, 3, 4, 5, 6, 7, 8];
    const KEY: [u8; 32] = [7; 32];

    #[test]
    fn accepts_a_production_key_and_reports_its_id() {
        let k = validate(&tauri_pub(
            "minisign public key: 0807060504030201",
            b"Ed",
            ID,
            KEY,
        ))
        .unwrap();
        assert_eq!(
            k,
            ValidKey {
                kind: KeyKind::Production,
                key_id: "0807060504030201".into()
            }
        );
        assert_eq!(
            refusal(&tauri_pub("minisign public key", b"Ed", ID, KEY), false),
            None
        );
    }

    #[test]
    fn test_marker_is_test_only() {
        let t = tauri_pub(
            &format!("{TEST_KEY_MARKER} minisign public key"),
            b"Ed",
            ID,
            KEY,
        );
        assert_eq!(validate(&t).unwrap().kind, KeyKind::Test);
        assert!(refusal(&t, false).unwrap().contains("throwaway test key"));
        assert_eq!(refusal(&t, true), None);
        let p = tauri_pub("minisign public key", b"Ed", ID, KEY);
        assert!(
            refusal(&p, true)
                .unwrap()
                .contains("accept only keys marked")
        );
    }

    #[test]
    fn refuses_missing_placeholder_and_malformed_keys() {
        assert_eq!(validate(""), Err(KeyError::Missing));
        assert_eq!(validate("  \n"), Err(KeyError::Missing));
        for p in [
            "REPLACE_WITH_PUBKEY",
            "<placeholder>",
            "TODO",
            "dW50cnVzdGVkIGV4YW1wbGU=",
        ] {
            assert!(
                matches!(
                    validate(p),
                    Err(KeyError::Placeholder(_)) | Err(KeyError::Malformed(_))
                ),
                "{p}"
            );
        }
        assert!(matches!(
            validate("not base64!!"),
            Err(KeyError::Malformed(_))
        ));
        assert!(matches!(
            validate(&STANDARD.encode("no comment line\nRWQ=")),
            Err(KeyError::Malformed(_))
        ));
        assert!(matches!(
            validate(&STANDARD.encode("untrusted comment: x\nRWQ=\n")),
            Err(KeyError::Malformed(_))
        ));
        assert!(matches!(
            validate(&tauri_pub("example key", b"Ed", ID, KEY)),
            Err(KeyError::Placeholder(_))
        ));
        assert!(matches!(
            validate(&tauri_pub("k", b"Ed", ID, [0; 32])),
            Err(KeyError::Placeholder(_))
        ));
    }

    #[test]
    fn refuses_other_algorithms() {
        assert_eq!(
            validate(&tauri_pub("k", b"SL", ID, KEY)),
            Err(KeyError::WrongAlgorithm("SL".into()))
        );
    }

    #[test]
    fn refuses_published_keys() {
        // the updater plugin's own test key (tauri-plugin-updater 2.14.1 src/updater.rs)
        let published = STANDARD.encode(
            "untrusted comment: minisign public key: A49EF4746FA6E6D7\n\
             RWTX5qZvdPSepDGWg2bz8n6ArQnBMwgQK1geVosorcbLzcunD+KJ+cYe",
        );
        assert_eq!(
            validate(&published),
            Err(KeyError::Published("A49EF4746FA6E6D7".into()))
        );
    }
}
