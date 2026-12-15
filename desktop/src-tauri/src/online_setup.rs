//! Standalone first-install client. The release build pins the exact native installer
//! inside this executable. It never accepts an installer URL or digest from the network.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use aeroforge_desktop::{endpoints, service, updater};
use sha2::{Digest, Sha256};

type Result<T> = std::result::Result<T, Box<dyn Error>>;

struct Installer<'a> {
    file: &'a str,
    bytes: u64,
    digest: &'a str,
}

impl<'a> Installer<'a> {
    fn parse(pin: &'a str) -> Result<Self> {
        let mut fields = pin.split(' ');
        let (Some(digest), Some(size), Some(file), None) =
            (fields.next(), fields.next(), fields.next(), fields.next())
        else {
            return Err(
                "Missing installer details. Get online setup from AeroForge Releases.".into(),
            );
        };
        let bytes = size.parse()?;
        if bytes == 0
            || digest.len() != 64
            || !digest.bytes().all(|b| b.is_ascii_hexdigit())
            || !file.starts_with("AeroForge_")
            || !file
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
        {
            return Err("Invalid installer details.".into());
        }
        Ok(Self {
            file,
            bytes,
            digest,
        })
    }

    fn url(&self) -> Result<url::Url> {
        #[cfg(not(feature = "throwaway-test-key"))]
        let base = format!(
            "{}/download/v{}",
            endpoints::RELEASES_PAGE,
            env!("CARGO_PKG_VERSION")
        );
        #[cfg(feature = "throwaway-test-key")]
        let base = {
            let port: u16 = std::env::var("AEROFORGE_TEST_SETUP_PORT")
                .map_err(|_| "Test build only. A local HTTPS test server is required.")?
                .parse()?;
            format!("https://127.0.0.1:{port}")
        };
        Ok(endpoints::check(&format!("{base}/{}", self.file))?)
    }

    async fn download(&self, url: url::Url, parent: &Path) -> Result<PathBuf> {
        let client = updater::manifest_client(updater::DOWNLOAD_TIMEOUT)?;
        let response = client.get(url).send().await?;
        self.save(response, parent).await
    }

    async fn save(&self, mut response: reqwest::Response, parent: &Path) -> Result<PathBuf> {
        if response.status() != reqwest::StatusCode::OK {
            return Err(format!("Installer unavailable (HTTP {}).", response.status()).into());
        }
        if response.content_length().is_some_and(|n| n != self.bytes) {
            return Err("Unexpected installer length.".into());
        }
        let mut builder = tempfile::Builder::new();
        builder.prefix("AeroForge-");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            builder.permissions(fs::Permissions::from_mode(0o700));
        }
        let dir = builder.tempdir_in(parent)?;
        let partial = dir.path().join("download.part");
        let mut output = File::create_new(&partial)?;
        let mut hash = Sha256::new();
        let mut received = 0;
        let mut progress = None;
        while let Some(chunk) = response.chunk().await? {
            if chunk.len() as u64 > self.bytes - received {
                return Err("Installer exceeded the expected size.".into());
            }
            output.write_all(&chunk)?;
            hash.update(&chunk);
            received += chunk.len() as u64;
            let percent = received.saturating_mul(100) / self.bytes;
            if progress != Some(percent) {
                eprint!("\rDownloading AeroForge… {percent:3}%");
                progress = Some(percent);
            }
        }
        eprintln!();
        output.sync_all()?;
        drop(output);
        if received != self.bytes
            || hash
                .finalize()
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
                != self.digest
        {
            return Err("Installer failed verification. The download was discarded.".into());
        }
        let path = dir.path().join(self.file);
        mark_download(&partial)?;
        fs::rename(partial, &path)?;
        // Native installers may keep reading after the opener returns. Retain only verified files.
        let _ = dir.keep();
        Ok(path)
    }
}

// Keep the operating system's checks for downloads from the Internet.
#[cfg(target_os = "macos")]
fn mark_download(path: &Path) -> Result<()> {
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)?
        .as_secs();
    if !service::command("/usr/bin/xattr")
        .args([
            "-w",
            "com.apple.quarantine",
            &format!("0083;{timestamp:x};AeroForge Setup;"),
        ])
        .arg(path)
        .status()?
        .success()
    {
        return Err("Could not mark the downloaded disk image for Gatekeeper.".into());
    }
    Ok(())
}

#[cfg(windows)]
fn mark_download(path: &Path) -> Result<()> {
    let mut zone = path.as_os_str().to_owned();
    zone.push(":Zone.Identifier");
    fs::write(zone, b"[ZoneTransfer]\r\nZoneId=3\r\n")?;
    Ok(())
}

#[cfg(target_os = "linux")]
fn mark_download(_: &Path) -> Result<()> {
    Ok(())
}

fn open_installer(path: &Path) -> Result<()> {
    #[cfg(target_os = "macos")]
    let opener = PathBuf::from("/usr/bin/open");
    #[cfg(target_os = "linux")]
    let opener = PathBuf::from("/usr/bin/xdg-open");
    #[cfg(windows)]
    let opener = PathBuf::from(std::env::var_os("SystemRoot").ok_or("Missing SystemRoot")?)
        .join("explorer.exe");
    let status = service::command(opener).arg(path).status()?;
    if !cfg!(windows) && !status.success() {
        return Err("Open the verified installer above manually.".into());
    }
    Ok(())
}

async fn run() -> Result<()> {
    let package = Installer::parse(option_env!("AEROFORGE_SETUP_PIN").unwrap_or_default())?;
    let url = package.url()?;
    let download_only = std::env::args_os()
        .nth(1)
        .is_some_and(|s| s == "--download-only");
    let action = if download_only {
        ""
    } else {
        " and open it after verification"
    };
    let home = std::env::home_dir().ok_or("Cannot find your home folder.")?;
    let downloads = home.join("Downloads");
    let parent = if downloads.is_dir() { downloads } else { home };
    println!(
        "AeroForge {} online setup\n{url}",
        env!("CARGO_PKG_VERSION")
    );
    println!(
        "Download the full installer ({:.1} MiB) to {}{action}? [y/N]",
        package.bytes as f64 / 1048576.,
        parent.display()
    );
    let mut line = String::new();
    io::stdin().read_line(&mut line)?;
    if !matches!(line.trim().to_ascii_lowercase().as_str(), "y" | "yes") {
        return Ok(());
    }
    let path = package.download(url, &parent).await?;
    println!("Verified SHA-256. Installer saved to {}", path.display());
    if download_only {
        return Ok(());
    }
    open_installer(&path)
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    if let Err(error) = run().await {
        eprintln!(
            "Setup failed. {error}\nFull installers: {}\nPress Enter to close.",
            endpoints::RELEASES_PAGE
        );
        let _ = io::stdin().read_line(&mut String::new());
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;

    // SHA-256 is computed independently of the streamed writer, over the complete fixture.
    // Exact byte identity is required. No size or hash tolerance applies to executable data.
    fn pin() -> String {
        let digest: String = Sha256::digest(b"payload")
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        format!("{digest} 7 AeroForge_demo.dmg")
    }

    #[test]
    fn only_a_single_filename_and_valid_pin_are_accepted() {
        assert!(Installer::parse("").is_err());
        for bad in [
            "AeroForge_../x",
            "AeroForge_file?x",
            "AeroForge_\\x",
            "AeroForge_ x",
        ] {
            assert!(Installer::parse(&pin().replace("AeroForge_demo.dmg", bad)).is_err());
        }
        assert!(Installer::parse(&pin().replace(" 7 ", " 0 ")).is_err());
        assert!(Installer::parse(&pin()[1..]).is_err());
    }

    #[test]
    #[cfg(not(feature = "throwaway-test-key"))]
    fn versioned_github_url() {
        let pin = pin();
        let package = Installer::parse(&pin).unwrap();
        assert_eq!(
            package.url().unwrap().as_str(),
            format!(
                "https://github.com/bradwasf/aeroforge/releases/download/v{}/AeroForge_demo.dmg",
                env!("CARGO_PKG_VERSION")
            )
        );
    }

    #[tokio::test]
    async fn only_verified_bytes_survive_and_retries_never_overwrite() {
        let parent = tempfile::tempdir().unwrap();
        let pin = pin();
        let package = Installer::parse(&pin).unwrap();
        let response = |status, data: &'static str| {
            hyper::Response::builder()
                .status(status)
                .body(data)
                .unwrap()
                .into()
        };
        for bad in [
            response(404, "payload"),
            response(200, "payloa"),
            response(200, "payload!"),
            response(200, "PAYLOAD"),
        ] {
            assert!(package.save(bad, parent.path()).await.is_err());
            assert_eq!(parent.path().read_dir().unwrap().count(), 0);
        }
        let first = package
            .save(response(200, "payload"), parent.path())
            .await
            .unwrap();
        let second = package
            .save(response(200, "payload"), parent.path())
            .await
            .unwrap();
        assert_ne!(first, second);
        for file in [first, second] {
            assert_eq!(file.file_name().unwrap(), package.file);
            assert_eq!(fs::read(file).unwrap(), b"payload");
        }
    }
}
