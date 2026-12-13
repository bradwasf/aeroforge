//! One app instance per data folder, and so per AeroForge home (DV-31, restoring round 2's O-8).
//!
//! The first instance holds an exclusive OS lock (`flock` on POSIX, `LockFileEx` on Windows,
//! through `std::fs::File::try_lock`) on `<data>/instance.lock` for as long as it runs; the OS
//! releases it when the process ends for any reason. A second instance started on the same data
//! folder never runs the home migration, never starts a service and never reads a token: it
//! asks the first one to come to the front (`<data>/instance.activate`, which the first instance
//! polls and removes as its acknowledgement), reports that AeroForge is already running with
//! this data folder, and exits. If the first one does not acknowledge in time (it is still
//! starting, or hung), the second shows that message in its own window instead.
//!
//! An instance that is exiting stops answering ([`stop_answering`]), and a new instance retries
//! the lock before and after asking ([`claim_waiting`]): Tauri's `restart` after an update
//! starts the new process just before the old one exits, and the new one must take over, not
//! hand off to the instance that is going away.
//!
//! A per-data-folder lock rather than Tauri's per-application single-instance mechanism: two
//! installations or test environments with their own data folders stay independent.

use std::fs::{File, OpenOptions, TryLockError};
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

/// What a second instance reports (the round-2 O-8 wording "already in use" is kept).
pub const ALREADY_RUNNING: &str = "AeroForge is already running with this data folder (its data \
     is already in use by that AeroForge window, which has been brought to the front).";

/// The same, when the running instance did not answer the request to come to the front.
pub const ALREADY_RUNNING_NO_ANSWER: &str = "AeroForge is already running with this data folder \
     (its data is already in use by another AeroForge process, which did not respond). Switch to \
     that window, or quit it and start AeroForge again.";

/// How long a second instance waits for the first to acknowledge.
pub const HANDOFF_WAIT: Duration = Duration::from_secs(5);

/// How long a new instance retries the lock before asking (an instance restarting itself
/// exits right after starting its successor).
pub const RACE_WAIT: Duration = Duration::from_secs(1);

/// How long it retries after an unanswered request (an instance still stopping its service
/// takes at most `service::STOP_GRACE`).
pub const EXITING_WAIT: Duration = Duration::from_secs(20);

static ANSWERING: AtomicBool = AtomicBool::new(true);

/// This instance is exiting: leave requests unanswered so a successor takes the lock instead.
pub fn stop_answering() {
    ANSWERING.store(false, Ordering::SeqCst);
}

/// How often the first instance looks for a request.
const POLL: Duration = Duration::from_millis(250);

pub fn lock_path(data: &Path) -> PathBuf {
    data.join("instance.lock")
}

pub fn activate_path(data: &Path) -> PathBuf {
    data.join("instance.activate")
}

/// The result of trying to become the instance for a data folder.
#[derive(Debug)]
pub enum Claim {
    /// This is the only instance; keep the file open for the life of the process.
    First(File),
    /// Another instance holds the data folder.
    Running,
    /// The lock cannot be taken (read-only folder, no lock support): run without it; the
    /// service's own home lock still refuses a second service.
    Unavailable(String),
}

fn open_lock(path: &Path) -> std::io::Result<File> {
    let mut o = OpenOptions::new();
    o.read(true).write(true).create(true).truncate(false);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt as _;
        o.custom_flags(libc_o_nofollow());
    }
    o.open(path)
}

#[cfg(unix)]
const fn libc_o_nofollow() -> i32 {
    // O_NOFOLLOW: never write through a planted symlink (values from the platform headers)
    if cfg!(any(target_os = "macos", target_os = "ios")) {
        0x0100
    } else if cfg!(any(target_arch = "aarch64", target_arch = "arm")) {
        0o100000
    } else {
        0o400000
    }
}

/// Try to become the instance for `data`.
pub fn claim(data: &Path) -> Claim {
    let f = match open_lock(&lock_path(data)) {
        Ok(f) => f,
        Err(e) => return Claim::Unavailable(e.to_string()),
    };
    match f.try_lock() {
        Ok(()) => {
            let _ = f.set_len(0);
            let _ = (&f).write_all(format!("{}\n", std::process::id()).as_bytes());
            Claim::First(f)
        }
        Err(TryLockError::WouldBlock) => Claim::Running,
        Err(TryLockError::Error(e)) => Claim::Unavailable(e.to_string()),
    }
}

/// [`claim`], retrying for up to `wait` while another instance holds the lock.
pub fn claim_waiting(data: &Path, wait: Duration) -> Claim {
    let end = Instant::now() + wait;
    loop {
        match claim(data) {
            Claim::Running if Instant::now() < end => std::thread::sleep(Duration::from_millis(50)),
            other => return other,
        }
    }
}

/// Second instance: ask the first to come to the front. True if it acknowledged (removed the
/// request) within `wait`.
pub fn request_activation(data: &Path, wait: Duration) -> bool {
    let p = activate_path(data);
    if std::fs::write(&p, format!("{}\n", std::process::id())).is_err() {
        return false;
    }
    let end = Instant::now() + wait;
    while Instant::now() < end {
        if !p.exists() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = std::fs::remove_file(&p);
    false
}

/// First instance: call `on_request` (from a background thread) each time a second instance
/// asks, after acknowledging it.
pub fn serve_activation(data: PathBuf, on_request: impl Fn() + Send + 'static) {
    std::thread::spawn(move || {
        let p = activate_path(&data);
        let _ = std::fs::remove_file(&p); // a request left by an earlier run is stale
        loop {
            if ANSWERING.load(Ordering::SeqCst) && p.exists() && std::fs::remove_file(&p).is_ok() {
                on_request();
            }
            std::thread::sleep(POLL);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicUsize, Ordering};

    #[test]
    fn only_one_instance_per_data_folder_and_the_lock_ends_with_its_holder() {
        let d = tempfile::tempdir().unwrap();
        let first = match claim(d.path()) {
            Claim::First(f) => f,
            other => panic!("{other:?}"),
        };
        assert!(matches!(claim(d.path()), Claim::Running));
        let other = tempfile::tempdir().unwrap();
        assert!(
            matches!(claim(other.path()), Claim::First(_)),
            "another folder is independent"
        );
        drop(first);
        // `claim_waiting`, not `claim`: a test running in parallel that starts a child process
        // can hold a copy of the lock's descriptor for the instant between fork and exec (the
        // descriptor is close-on-exec), which keeps the lock for that instant. The app's own
        // successor path waits the same way (`a_successor_takes_over_...`).
        assert!(matches!(
            claim_waiting(d.path(), Duration::from_secs(2)),
            Claim::First(_)
        ));
    }

    #[test]
    fn a_second_instance_hands_off_to_the_first() {
        let d = tempfile::tempdir().unwrap();
        let asked = Arc::new(AtomicUsize::new(0));
        let a = asked.clone();
        serve_activation(d.path().to_path_buf(), move || {
            a.fetch_add(1, Ordering::SeqCst);
        });
        std::thread::sleep(Duration::from_millis(100));
        assert!(request_activation(d.path(), HANDOFF_WAIT));
        assert_eq!(asked.load(Ordering::SeqCst), 1);
        assert!(!activate_path(d.path()).exists());
    }

    #[test]
    fn a_successor_takes_over_from_an_instance_that_is_exiting() {
        let d = tempfile::tempdir().unwrap();
        let old = match claim(d.path()) {
            Claim::First(f) => f,
            other => panic!("{other:?}"),
        };
        let t = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(300));
            drop(old); // the old process exits
        });
        assert!(matches!(
            claim_waiting(d.path(), RACE_WAIT),
            Claim::First(_)
        ));
        t.join().unwrap();
        let held = claim(d.path());
        assert!(matches!(
            claim_waiting(d.path(), Duration::from_millis(200)),
            Claim::Running
        ));
        drop(held);
    }

    #[test]
    fn no_answer_is_reported_and_leaves_no_request() {
        let d = tempfile::tempdir().unwrap();
        assert!(!request_activation(d.path(), Duration::from_millis(300)));
        assert!(!activate_path(d.path()).exists());
    }

    #[cfg(unix)]
    #[test]
    fn a_planted_lock_symlink_is_never_followed() {
        let d = tempfile::tempdir().unwrap();
        let target = d.path().join("elsewhere");
        std::os::unix::fs::symlink(&target, lock_path(d.path())).unwrap();
        assert!(matches!(claim(d.path()), Claim::Unavailable(_)));
        assert!(!target.exists());
    }

    #[test]
    fn the_messages_keep_the_o8_wording() {
        assert!(ALREADY_RUNNING.contains("already in use"));
        assert!(ALREADY_RUNNING_NO_ANSWER.contains("already in use"));
    }
}
