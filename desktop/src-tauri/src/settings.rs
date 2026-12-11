//! Desktop settings: versioned schema, migrations with automatic backup, restore and a
//! downgrade guard (docs/design/desktop-updater.md §3.7; the AeroForge home follows the same
//! protocol in `aeroforge.project.datastore`).
//!
//! File: `<data>/desktop-settings.json`. Backups: `<data>/backups/desktop-settings/
//! <UTC>-v<from>-to-v<to>-<app version>/{desktop-settings.json, manifest.json}`, where the
//! manifest records the SHA-256 of the saved file.

use std::fs;
use std::io::Write as _;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

/// Schema version this build writes.
#[cfg(not(feature = "test-settings-v2"))]
pub const CURRENT_SCHEMA: u32 = 1;
/// Test builds for the N → N+1 lifecycle test add a synthetic step 1 → 2.
#[cfg(feature = "test-settings-v2")]
pub const CURRENT_SCHEMA: u32 = 2;

pub const FILE_NAME: &str = "desktop-settings.json";

/// Whether the app may contact the update endpoint on its own.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum AutoCheck {
    /// Not decided yet: no network request until the user answers (first-run question).
    #[default]
    Ask,
    On,
    Off,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "lowercase")]
pub enum Channel {
    #[default]
    Stable,
    Beta,
}

/// The desktop settings document (current schema).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Settings {
    pub schema_version: u32,
    #[serde(default)]
    pub auto_check: AutoCheck,
    #[serde(default)]
    pub channel: Channel,
    /// Unix seconds of the last *successful* update check (local only, never sent).
    #[serde(default)]
    pub last_check_unix: Option<u64>,
    /// Added by the synthetic test migration (test builds only).
    #[cfg(feature = "test-settings-v2")]
    #[serde(default)]
    pub test_v2_marker: Option<String>,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            schema_version: CURRENT_SCHEMA,
            auto_check: AutoCheck::Ask,
            channel: Channel::Stable,
            last_check_unix: None,
            #[cfg(feature = "test-settings-v2")]
            test_v2_marker: None,
        }
    }
}

/// One migration step: rewrites the raw JSON document from `from` to `from + 1`.
pub struct Migration {
    pub from: u32,
    pub description: &'static str,
    pub apply: fn(&mut Value) -> Result<(), String>,
}

#[cfg(feature = "test-settings-v2")]
fn test_step_1_to_2(doc: &mut Value) -> Result<(), String> {
    if std::env::var_os("AEROFORGE_TEST_FAIL_MIGRATION").is_some() {
        return Err("synthetic failure requested by AEROFORGE_TEST_FAIL_MIGRATION".into());
    }
    let obj = doc
        .as_object_mut()
        .ok_or("settings document is not an object")?;
    obj.insert(
        "test_v2_marker".into(),
        Value::String("migrated from v1".into()),
    );
    Ok(())
}

/// The production chain (empty: schema 1 is the first). Test builds add 1 → 2.
pub fn migrations() -> Vec<Migration> {
    #[cfg(feature = "test-settings-v2")]
    return vec![Migration {
        from: 1,
        description: "synthetic test step (lifecycle test only)",
        apply: test_step_1_to_2,
    }];
    #[cfg(not(feature = "test-settings-v2"))]
    Vec::new()
}

/// What happened while loading.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum LoadState {
    Created,
    Current,
    Migrated {
        from: u32,
        to: u32,
        backup: PathBuf,
    },
    /// A step failed; the original file was restored byte-identical (verified).
    MigrationFailed {
        error: String,
        backup: PathBuf,
    },
    /// Written by a newer AeroForge: left untouched; this session runs on defaults, read-only.
    NewerThanSupported {
        found: u32,
        supported: u32,
    },
    /// Unreadable: left untouched (renamed copy kept); defaults in use, read-only.
    Unreadable {
        error: String,
    },
}

#[derive(Debug, Clone)]
pub struct Loaded {
    pub settings: Settings,
    pub state: LoadState,
    /// When true the app must not write the settings file this session.
    pub read_only: bool,
}

pub(crate) fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// UTC timestamp `YYYYMMDDTHHMMSSZ` from the system clock (no time-zone database needed).
pub fn utc_stamp(unix: u64) -> String {
    let days = (unix / 86_400) as i64;
    let secs = unix % 86_400;
    // civil_from_days (H. Hinnant, public-domain algorithm)
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    format!(
        "{y:04}{m:02}{d:02}T{:02}{:02}{:02}Z",
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

pub fn now_unix() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// Write `bytes` to `path` atomically (temp file in the same directory, fsync, rename).
pub fn atomic_write(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let dir = path.parent().unwrap_or(Path::new("."));
    fs::create_dir_all(dir)?;
    let tmp = dir.join(format!(
        ".{}.{}.tmp",
        path.file_name().and_then(|n| n.to_str()).unwrap_or("file"),
        std::process::id()
    ));
    {
        let mut f = fs::File::create(&tmp)?;
        f.write_all(bytes)?;
        f.sync_all()?;
    }
    fs::rename(&tmp, path).inspect_err(|_| {
        let _ = fs::remove_file(&tmp);
    })
}

#[derive(Debug, Serialize, Deserialize)]
struct BackupManifest {
    format: String,
    file: String,
    sha256: String,
    from_version: u32,
    to_version: u32,
    app_version: String,
    created_unix: u64,
}

const BACKUP_FORMAT: &str = "aeroforge.desktop-settings-backup";

/// The settings store rooted at the app data directory.
#[derive(Debug, Clone)]
pub struct Store {
    pub path: PathBuf,
    pub backups: PathBuf,
    pub app_version: String,
}

/// One backup, as listed for the Updates window.
#[derive(Debug, Clone, Serialize)]
pub struct BackupInfo {
    pub name: String,
    pub from_version: u32,
    pub to_version: u32,
    pub app_version: String,
    pub created_unix: u64,
    pub intact: bool,
}

impl Store {
    pub fn new(data_dir: &Path, app_version: &str) -> Self {
        Self {
            path: data_dir.join(FILE_NAME),
            backups: data_dir.join("backups").join("desktop-settings"),
            app_version: app_version.to_string(),
        }
    }

    /// Load, migrating with a backup if needed (see [`LoadState`]).
    pub fn load(&self) -> Loaded {
        self.load_with(&migrations(), CURRENT_SCHEMA)
    }

    /// [`Self::load`] with an explicit chain (tests).
    pub fn load_with(&self, chain: &[Migration], target: u32) -> Loaded {
        let defaults = || Settings {
            schema_version: target,
            ..Settings::default()
        };
        let original = match fs::read(&self.path) {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                let s = defaults();
                let state = match self.write(&s) {
                    Ok(()) => LoadState::Created,
                    Err(e) => LoadState::Unreadable {
                        error: format!("cannot create: {e}"),
                    },
                };
                let read_only = !matches!(state, LoadState::Created);
                return Loaded {
                    settings: s,
                    state,
                    read_only,
                };
            }
            Err(e) => {
                return Loaded {
                    settings: defaults(),
                    state: LoadState::Unreadable {
                        error: e.to_string(),
                    },
                    read_only: true,
                };
            }
        };
        let mut doc: Value = match serde_json::from_slice(&original) {
            Ok(v) => v,
            Err(e) => {
                return Loaded {
                    settings: defaults(),
                    state: LoadState::Unreadable {
                        error: format!("invalid JSON: {e}"),
                    },
                    read_only: true,
                };
            }
        };
        let found = match doc.get("schema_version").and_then(Value::as_u64) {
            Some(v) if v <= u32::MAX as u64 => v as u32,
            _ => {
                return Loaded {
                    settings: defaults(),
                    state: LoadState::Unreadable {
                        error: "missing schema_version".into(),
                    },
                    read_only: true,
                };
            }
        };
        if found > target {
            return Loaded {
                settings: defaults(),
                state: LoadState::NewerThanSupported {
                    found,
                    supported: target,
                },
                read_only: true,
            };
        }
        if found == target {
            return match serde_json::from_value::<Settings>(doc) {
                Ok(s) => Loaded {
                    settings: s,
                    state: LoadState::Current,
                    read_only: false,
                },
                Err(e) => Loaded {
                    settings: defaults(),
                    state: LoadState::Unreadable {
                        error: e.to_string(),
                    },
                    read_only: true,
                },
            };
        }
        // older: back up, migrate step by step, write, verify; restore on any failure
        let backup = match self.backup(&original, found, target) {
            Ok(b) => b,
            Err(e) => {
                return Loaded {
                    settings: defaults(),
                    state: LoadState::MigrationFailed {
                        error: format!("backup failed, nothing migrated: {e}"),
                        backup: PathBuf::new(),
                    },
                    read_only: true,
                };
            }
        };
        let result = (|| -> Result<Settings, String> {
            for v in found..target {
                let step = chain
                    .iter()
                    .find(|m| m.from == v)
                    .ok_or_else(|| format!("no migration from schema {v}"))?;
                (step.apply)(&mut doc).map_err(|e| format!("step {v}->{}: {e}", v + 1))?;
                doc["schema_version"] = Value::from(v + 1);
            }
            let s: Settings = serde_json::from_value(doc.clone()).map_err(|e| e.to_string())?;
            self.write(&s).map_err(|e| e.to_string())?;
            let reread: Settings =
                serde_json::from_slice(&fs::read(&self.path).map_err(|e| e.to_string())?)
                    .map_err(|e| format!("verification failed: {e}"))?;
            if reread != s {
                return Err("verification failed: re-read differs".into());
            }
            Ok(s)
        })();
        match result {
            Ok(s) => Loaded {
                settings: s,
                state: LoadState::Migrated {
                    from: found,
                    to: target,
                    backup,
                },
                read_only: false,
            },
            Err(error) => {
                let restored = self.restore_bytes(&backup);
                let error = match restored {
                    Ok(()) => error,
                    Err(r) => format!(
                        "{error}; restore ALSO failed ({r}); backup kept at {}",
                        backup.display()
                    ),
                };
                Loaded {
                    settings: defaults(),
                    state: LoadState::MigrationFailed { error, backup },
                    read_only: true,
                }
            }
        }
    }

    /// Persist settings (atomic). Callers must respect [`Loaded::read_only`].
    pub fn write(&self, s: &Settings) -> std::io::Result<()> {
        let mut bytes = serde_json::to_vec_pretty(s).map_err(std::io::Error::other)?;
        bytes.push(b'\n');
        atomic_write(&self.path, &bytes)
    }

    fn backup(&self, original: &[u8], from: u32, to: u32) -> std::io::Result<PathBuf> {
        let created = now_unix();
        let mut dir = self.backups.join(format!(
            "{}-v{from}-to-v{to}-{}",
            utc_stamp(created),
            self.app_version
        ));
        let mut n = 1;
        while dir.exists() {
            dir = self.backups.join(format!(
                "{}-v{from}-to-v{to}-{}-{n}",
                utc_stamp(created),
                self.app_version
            ));
            n += 1;
        }
        fs::create_dir_all(&dir)?;
        let copy = dir.join(FILE_NAME);
        atomic_write(&copy, original)?;
        if fs::read(&copy)? != original {
            return Err(std::io::Error::other(
                "backup copy differs from the original",
            ));
        }
        let manifest = BackupManifest {
            format: BACKUP_FORMAT.into(),
            file: FILE_NAME.into(),
            sha256: sha256_hex(original),
            from_version: from,
            to_version: to,
            app_version: self.app_version.clone(),
            created_unix: created,
        };
        atomic_write(
            &dir.join("manifest.json"),
            &serde_json::to_vec_pretty(&manifest).map_err(std::io::Error::other)?,
        )?;
        Ok(dir)
    }

    fn verified_backup_bytes(dir: &Path) -> Result<(BackupManifest, Vec<u8>), String> {
        let m: BackupManifest = serde_json::from_slice(
            &fs::read(dir.join("manifest.json")).map_err(|e| e.to_string())?,
        )
        .map_err(|e| e.to_string())?;
        if m.format != BACKUP_FORMAT || m.file != FILE_NAME {
            return Err("not a desktop-settings backup".into());
        }
        let bytes = fs::read(dir.join(FILE_NAME)).map_err(|e| e.to_string())?;
        if sha256_hex(&bytes) != m.sha256 {
            return Err("backup is damaged (hash mismatch)".into());
        }
        Ok((m, bytes))
    }

    fn restore_bytes(&self, dir: &Path) -> Result<(), String> {
        let (m, bytes) = Self::verified_backup_bytes(dir)?;
        atomic_write(&self.path, &bytes).map_err(|e| e.to_string())?;
        let now = fs::read(&self.path).map_err(|e| e.to_string())?;
        if sha256_hex(&now) != m.sha256 {
            return Err("restored file does not match the backup".into());
        }
        Ok(())
    }

    /// Restore a named backup (user action, e.g. after reinstalling an older version). The
    /// current file is itself saved first as a backup, so the restore can be undone.
    pub fn restore(&self, name: &str) -> Result<PathBuf, String> {
        if name.is_empty() || name.contains(['/', '\\']) || name == "." || name == ".." {
            return Err("invalid backup name".into());
        }
        let dir = self.backups.join(name);
        Self::verified_backup_bytes(&dir)?;
        if let Ok(current) = fs::read(&self.path) {
            let v = serde_json::from_slice::<Value>(&current)
                .ok()
                .and_then(|d| d.get("schema_version").and_then(Value::as_u64))
                .unwrap_or(0) as u32;
            self.backup(&current, v, v)
                .map_err(|e| format!("cannot save the current file first: {e}"))?;
        }
        self.restore_bytes(&dir)?;
        Ok(dir)
    }

    /// Backups, newest first, with integrity checked.
    pub fn list_backups(&self) -> Vec<BackupInfo> {
        let mut out = Vec::new();
        let Ok(rd) = fs::read_dir(&self.backups) else {
            return out;
        };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            match Self::verified_backup_bytes(&e.path()) {
                Ok((m, _)) => out.push(BackupInfo {
                    name,
                    from_version: m.from_version,
                    to_version: m.to_version,
                    app_version: m.app_version,
                    created_unix: m.created_unix,
                    intact: true,
                }),
                Err(_) => out.push(BackupInfo {
                    name,
                    from_version: 0,
                    to_version: 0,
                    app_version: String::new(),
                    created_unix: 0,
                    intact: false,
                }),
            }
        }
        out.sort_by(|a, b| b.name.cmp(&a.name));
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn v1(auto: &str) -> String {
        format!(
            "{{\"schema_version\": 1, \"auto_check\": \"{auto}\", \"channel\": \"beta\", \"last_check_unix\": 5}}\n"
        )
    }

    fn step_ok(doc: &mut Value) -> Result<(), String> {
        doc.as_object_mut().unwrap().remove("channel");
        Ok(())
    }
    fn step_fail(doc: &mut Value) -> Result<(), String> {
        doc.as_object_mut()
            .unwrap()
            .insert("half".into(), Value::Bool(true));
        Err("synthetic failure".into())
    }

    fn store(dir: &Path) -> Store {
        Store::new(dir, "9.8.7")
    }

    #[test]
    fn creates_defaults_on_first_run() {
        let d = tempfile::tempdir().unwrap();
        let l = store(d.path()).load_with(&[], 1);
        assert_eq!(l.state, LoadState::Created);
        assert_eq!(
            l.settings.auto_check,
            AutoCheck::Ask,
            "no network until the user decides"
        );
        assert!(d.path().join(FILE_NAME).exists());
    }

    #[test]
    fn forward_migration_backs_up_the_original() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        fs::write(&s.path, v1("on")).unwrap();
        let chain = [Migration {
            from: 1,
            description: "drop channel",
            apply: step_ok,
        }];
        // a v2 document of the *current* struct shape: channel falls back to its default
        let l = s.load_with(&chain, 2);
        let LoadState::Migrated {
            from: 1,
            to: 2,
            backup,
        } = &l.state
        else {
            panic!("{:?}", l.state)
        };
        assert_eq!(l.settings.schema_version, 2);
        assert_eq!(l.settings.channel, Channel::Stable);
        assert_eq!(l.settings.auto_check, AutoCheck::On);
        assert_eq!(
            fs::read_to_string(backup.join(FILE_NAME)).unwrap(),
            v1("on")
        );
        let m: BackupManifest =
            serde_json::from_slice(&fs::read(backup.join("manifest.json")).unwrap()).unwrap();
        assert_eq!(m.sha256, sha256_hex(v1("on").as_bytes()));
        assert_eq!(s.list_backups().len(), 1);
        // reload: current now
        assert_eq!(s.load_with(&chain, 2).state, LoadState::Current);
    }

    #[test]
    fn failed_migration_restores_the_original_byte_identical() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        fs::write(&s.path, v1("off")).unwrap();
        let chain = [Migration {
            from: 1,
            description: "fails",
            apply: step_fail,
        }];
        let l = s.load_with(&chain, 2);
        assert!(
            matches!(l.state, LoadState::MigrationFailed { .. }),
            "{:?}",
            l.state
        );
        assert!(l.read_only);
        assert_eq!(fs::read_to_string(&s.path).unwrap(), v1("off"));
        // missing step is a failure too, with the file untouched
        let l = s.load_with(&[], 3);
        assert!(matches!(l.state, LoadState::MigrationFailed { .. }));
        assert_eq!(fs::read_to_string(&s.path).unwrap(), v1("off"));
    }

    #[test]
    fn downgrade_guard_never_writes_a_newer_file() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        let newer = "{\"schema_version\": 7, \"auto_check\": \"on\", \"future_field\": 1}\n";
        fs::write(&s.path, newer).unwrap();
        let l = s.load_with(&[], 1);
        assert_eq!(
            l.state,
            LoadState::NewerThanSupported {
                found: 7,
                supported: 1
            }
        );
        assert!(l.read_only);
        assert_eq!(
            l.settings.auto_check,
            AutoCheck::Ask,
            "defaults, so no surprise network use"
        );
        assert_eq!(fs::read_to_string(&s.path).unwrap(), newer);
        assert!(!s.backups.exists());
    }

    #[test]
    fn rollback_restores_the_pre_migration_backup() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        fs::write(&s.path, v1("on")).unwrap();
        let chain = [Migration {
            from: 1,
            description: "drop channel",
            apply: step_ok,
        }];
        let LoadState::Migrated { backup, .. } = s.load_with(&chain, 2).state else {
            panic!()
        };
        // the older build (schema 1) sees the newer file, refuses it, then the user restores
        assert!(matches!(
            s.load_with(&[], 1).state,
            LoadState::NewerThanSupported { .. }
        ));
        let name = backup.file_name().unwrap().to_str().unwrap();
        s.restore(name).unwrap();
        assert_eq!(fs::read_to_string(&s.path).unwrap(), v1("on"));
        assert_eq!(s.load_with(&[], 1).state, LoadState::Current);
        // the v2 file was saved before being replaced: two backups now
        assert_eq!(s.list_backups().len(), 2);
        assert!(s.restore("../x").is_err());
    }

    #[test]
    fn damaged_backup_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        fs::write(&s.path, v1("on")).unwrap();
        let chain = [Migration {
            from: 1,
            description: "x",
            apply: step_ok,
        }];
        let LoadState::Migrated { backup, .. } = s.load_with(&chain, 2).state else {
            panic!()
        };
        fs::write(backup.join(FILE_NAME), "tampered").unwrap();
        let name = backup.file_name().unwrap().to_str().unwrap().to_string();
        assert!(s.restore(&name).unwrap_err().contains("damaged"));
        assert!(!s.list_backups()[0].intact);
    }

    #[test]
    fn unreadable_file_is_left_alone() {
        let d = tempfile::tempdir().unwrap();
        let s = store(d.path());
        fs::write(&s.path, "{not json").unwrap();
        let l = s.load_with(&[], 1);
        assert!(matches!(l.state, LoadState::Unreadable { .. }) && l.read_only);
        assert_eq!(fs::read_to_string(&s.path).unwrap(), "{not json");
    }

    #[test]
    fn utc_stamp_known_values() {
        assert_eq!(utc_stamp(0), "19700101T000000Z");
        // `date -u -r 1796906096` prints 2026-12-10T12:34:56Z
        assert_eq!(utc_stamp(1_796_906_096), "20261210T123456Z");
        // `date -u -r 1709164800` prints 2024-02-29T00:00:00Z (leap day)
        assert_eq!(utc_stamp(1_709_164_800), "20240229T000000Z");
    }
}
