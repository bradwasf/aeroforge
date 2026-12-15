"""Exercise a throwaway Windows NSIS build on an ephemeral GitHub runner only.

No credentials, signing, component bundle or uploads. Release licensing checks remain
mandatory for distribution. This build uses the lifecycle test runtime exception.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
SCRIPTS = DESKTOP / "scripts"
sys.path.insert(0, str(SCRIPTS))
import lifecycle_test as lt  # noqa: E402
import testkeys  # noqa: E402

TARGET = "x86_64-pc-windows-msvc"


def _script(name: str, *args: str | Path) -> None:
    subprocess.run([sys.executable, SCRIPTS / name, *args], check=True)


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _build(work: Path) -> Path:
    key, public = testkeys.generate(work / "keys")
    key.unlink()
    os.environ["AEROFORGE_TEST_UPDATER_PUBKEY"] = public
    _script("build_runtime.py", "--allow-licence-blockers")
    # The notices generator writes the actual per-target files before reporting unresolved
    # redistribution reviews. Only these private test packages may include unreviewed wheels.
    notices = DESKTOP / "notices-out"
    result = subprocess.run([sys.executable, SCRIPTS / "installer_notices.py", "--runtime",
                             DESKTOP / "runtime", "--target", TARGET, "--out", notices])
    if result.returncode:
        if result.returncode != 1 or not (notices / "source-offer.json").is_file():
            result.check_returncode()
        print("TEST ONLY: Windows notices reported release blockers. No binaries leave the runner.")
    subprocess.run([*testkeys.tauri_cli(), "build", "--target", TARGET, "--features",
                    "throwaway-test-key", "--config", "src-tauri/tauri.bundle.conf.json",
                    "--bundles", "nsis"], cwd=DESKTOP, check=True)
    assets = work / "assets"
    _script("package_updates.py", "--bundle-dir", DESKTOP / "src-tauri/target" / TARGET /
            "release/bundle", "--target", TARGET, "--version", (ROOT / "VERSION").read_text().strip(),
            "--out", assets)
    _script("online_setup.py", "--out", assets, "--target", TARGET, "--test-key")
    return assets


def _exercise(work: Path, assets: Path) -> Path:
    installer, = assets.glob("*-setup.exe")
    archive, = assets.glob("*-online.zip")
    # User requirement applies to actual ZIP and installer bytes. No rounding tolerance.
    initial, full = archive.stat().st_size, installer.stat().st_size
    print(f"Windows x64: ZIP={initial}, NSIS={full}, total={initial+full}, ratio={full/initial:.3f}")
    assert initial * 50 <= full
    with zipfile.ZipFile(archive) as z:
        exe = z.extract("AeroForge-Setup.exe", work)
    profile = work / "profile"
    downloads = profile / "Downloads"
    downloads.mkdir(parents=True)
    www = work / "https"
    www.mkdir()
    ca, cert, key = lt.make_ca_and_server(work / "certs", "setup")
    server = lt.Served(www, cert, key)

    def invoke(answer: str, *, trust: bool = True) -> subprocess.CompletedProcess:
        env = {**os.environ, "USERPROFILE": str(profile), "HOME": str(profile),
               "AEROFORGE_TEST_SETUP_PORT": str(server.port)}
        if trust:
            env["AEROFORGE_TEST_EXTRA_CA"] = str(ca)
        result = subprocess.run([exe, "--download-only"], env=env, text=True, input=answer+"\n",
                                capture_output=True, timeout=180, errors="replace")
        print(result.returncode, result.stdout, result.stderr[-240:])
        return result

    try:
        assert invoke("n").returncode == 0 and not server.requests
        assert invoke("y", trust=False).returncode != 0 and not server.requests
        missing = invoke("y")
        assert missing.returncode != 0 and "404" in missing.stderr
        served = www / installer.name
        shutil.copyfile(installer, served)
        with served.open("r+b") as f:
            first = f.read(1)
            f.seek(0)
            f.write(bytes([first[0] ^ 1]))
        bad = invoke("y")
        assert bad.returncode != 0 and "failed verification" in bad.stderr
        assert not list(downloads.iterdir())
        with served.open("r+b") as f:
            f.write(first)
        invoke("y").check_returncode()
        downloaded, = downloads.rglob("*.exe")
        # Compare every byte through an independent Python digest and inspect the NTFS stream.
        assert downloaded.name == installer.name and _digest(downloaded) == _digest(installer)
        assert "ZoneId=3" in Path(f"{downloaded}:Zone.Identifier").read_text().splitlines()
        assert [req["path"] for req in server.requests] == ["/" + installer.name] * 3
        print(f"PASS: decline, TLS, HTTP 404, corruption, cleanup, ZoneId=3, SHA256={_digest(downloaded)}")
        return downloaded
    finally:
        server.close()


def main() -> None:
    """Build and test without publishing on a fresh Windows x64 runner."""
    if (sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("SETUP_TEST_RUNNER") != "github-hosted" or not __debug__):
        raise SystemExit("Requires a disposable GitHub-hosted Windows runner with assertions enabled")
    with tempfile.TemporaryDirectory(dir=ROOT / "runs") as tmp:
        work = Path(tmp)
        downloaded = _exercise(work, _build(work))
        # Execute the verified installer in silent mode instead of driving Explorer in CI.
        destination = work / "installed"
        subprocess.run([downloaded, "/S", f"/D={destination}"], check=True, timeout=300)
        assert (destination / "aeroforge-desktop.exe").is_file()
        assert (destination / "web/index.html").is_file()
        assert not list((destination / "web").rglob("*.map"))
        print("Installed shell bytes:", (destination / "aeroforge-desktop.exe").stat().st_size)
        subprocess.run([destination / "runtime/python.exe", "-I", "-B", "-c",
                        "import aeroforge, aeroforge.server.app, aeroforge._core; "
                        "from aeroforge.reference.navion import shivers_aileron; "
                        "shivers_aileron(); print('PASS: installed runtime', aeroforge.__version__); "
                        "import sys; from aeroforge.service import AeroForgeService; "
                        "app = aeroforge.server.app.create_app(AeroForgeService('.')); "
                        "assert app.state.service.health()['solvers'] > 0; "
                        "assert app.state.service.list_node_types() and 'scipy' not in sys.modules; "
                        "from aeroforge.analyses.propulsion.propeller import actuator_disk_thrust_from_power; "
                        "actuator_disk_thrust_from_power(100000., 30., 1.2, 2.5, 0.8); "
                        "print('PASS: service discovery and first SciPy solve')"],
                       cwd=work, check=True, timeout=120)


if __name__ == "__main__":
    (ROOT / "runs").mkdir(exist_ok=True)
    main()
