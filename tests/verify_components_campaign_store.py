"""Clause checks of the component manager's trust, store and gc rules (design §4.3–§4.4, §5).

Each test names the design clause it checks; expectations come from the design text, not from
the implementation. Signed test repositories are built with throwaway keys at run time
(``components_helpers.Publisher``) and served over HTTPS on 127.0.0.1.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components import keysets
from aeroforge.components.cli import main
from aeroforge.components.errors import ComponentError, ExpiredIndexError, UsageError
from aeroforge.components.keysets import Keyset
from aeroforge.components.lockfile import component_provenance, lock_component, resolve
from aeroforge.components.publish import sign_detached
from aeroforge.components.runtime import find_executable
from aeroforge.components.signing import TEST_KEY_MARKER, generate_keypair
from aeroforge.components.store import default_root


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _run(exe: Path) -> str:
    return subprocess.run([str(exe)], input="quit\n", capture_output=True, text=True,
                          timeout=60, env={}, check=False).stdout


# ------------------------------------------------------------------------------- §4.3 (S6, S9)
def _packaged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raw: bytes | None) -> None:
    d = tmp_path / "trustpkg"
    d.mkdir(exist_ok=True)
    if raw is not None:
        (d / "keyset.json").write_bytes(raw)
    monkeypatch.setattr(keysets, "resources", types.SimpleNamespace(files=lambda _pkg: d))


def _keyset(comment: str, **kw) -> bytes:
    return Keyset.build([generate_keypair(comment).public], **kw)


@pytest.mark.parametrize("case", ["missing", "empty", "blank", "not-json", "placeholder",
                                  "test-marker", "bad-key", "no-keys"])
def test_s6_packaged_trust_root_loader_refuses(case, tmp_path, monkeypatch):
    """§4.3: the loader refuses a missing or empty file, placeholder markers, malformed keys and
    keys whose comment carries the test marker."""
    good = _keyset("AeroForge components key 2027")
    raw = {
        "missing": None, "empty": b"", "blank": b"  \n", "not-json": b"{nope",
        "placeholder": _keyset("REPLACE with the production key"),
        "test-marker": _keyset(TEST_KEY_MARKER),
        "bad-key": good.replace(json.loads(good)["keys"][0]["public_key"].encode(), b"RWQnotakey"),
        "no-keys": json.dumps({"format": keysets.KEYSET_FORMAT, "version": 1, "threshold": 1,
                               "keys": []}).encode(),
    }[case]
    _packaged(monkeypatch, tmp_path, raw)
    with pytest.raises(ComponentError):
        keysets.load_packaged_keyset()


def test_s6_packaged_trust_root_loader_accepts_a_real_looking_key(tmp_path, monkeypatch):
    _packaged(monkeypatch, tmp_path, _keyset("AeroForge components key 2027"))
    ks = keysets.load_packaged_keyset()
    assert ks.origin == "packaged" and ks.version == 1 and len(ks.keys) == 1


def _stored_keyset(store: Path) -> bytes:
    """``trust/keyset.json`` records the newest keyset's own bytes with the root it chains to."""
    return json.loads((store / "trust" / "keyset.json").read_text())["keyset"].encode()


def test_s9_newest_keyset_is_stored_and_never_goes_back(tmp_path, ca):
    """§4.3: the newest verified keyset is stored in <store>/trust/keyset.json and the client
    never goes back, also when a manager is opened again with the original trust root."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    old_keys = list(pub.signing_keys)
    pub.rotate()
    pub.publish(2)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        assert _stored_keyset(store) == pub.current_keyset_raw()
        # the mirror goes back to an index signed by the retired keyset 1
        pub.keyset_version = 1
        pub.publish(3, keys=old_keys)
        m2 = pub.manager(store, srv, ca)  # a new manager, original trust root file
        with pytest.raises(ComponentError):
            m2.refresh()
    assert _stored_keyset(store) == pub.current_keyset_raw()
    assert m2.trusted_keyset().version == 2


# ---------------------------------------------------------------------------- §4.3 (S7), §4.4
def test_s7_explicit_trust_root_is_labelled_override_in_record_provenance_and_output(
        tmp_path, ca, capsys):
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
    assert rec["trust_root"] == "override"
    assert component_provenance(resolve(m, "fakesolver"))["trust_root"] == "override"
    rc = main(["info", "fakesolver", "--json", "--root", str(store), "--trust-root",
               str(pub.trust_file)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert [r["trust_root"] for r in out["installed"]] == ["override"]


def test_s12_installed_components_keep_working_after_the_index_expires(tmp_path, ca):
    """§4.4 freeze: expiry refuses new installs but never affects installed components."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.0.0")
    pub.add_dataset("testdata")
    now = dt.datetime.now(dt.UTC)
    pub.publish(1, issued=now - dt.timedelta(days=1), expires_days=2)
    at = {"t": now}
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca, now=lambda: at["t"])
        m.refresh()
        m.install("fakesolver")
        at["t"] = now + dt.timedelta(days=30)
        with pytest.raises(ExpiredIndexError):
            m.install("testdata")
    exe = find_executable("fakesolver", manager=m)
    assert "FAKESOLVER Version 1.0.0" in _run(exe)
    assert [r.status for r in m.verify("fakesolver")] == ["ok"]


def test_s12_allow_expired_is_offered_on_import_bundle_only(tmp_path):
    for cmd in (["install", "x"], ["update"], ["sources", "refresh"]):
        with pytest.raises(SystemExit) as e:
            main([*cmd, "--allow-expired", "--root", str(tmp_path / "s")])
        assert e.value.code == 2, cmd


def test_s13_verify_flags_an_installed_revoked_version_and_keeps_it(tmp_path, ca):
    """§4.4: revoked versions cannot be installed, verify flags installed ones, nothing is
    deleted."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.0.0")
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        m.install("fakesolver")
        pub.publish(2, revoked=[{"id": "fakesolver", "version": "1.0.0", "revision": 1,
                                 "reason": "miscompiled"}])
        m.refresh()
    res = m.verify("fakesolver")
    assert [r.status for r in res] == ["revoked"]
    assert any("miscompiled" in d for d in res[0].details)
    assert [r["version"] for r in m.installed("fakesolver")] == ["1.0.0"]
    assert "FAKESOLVER" in _run(find_executable("fakesolver", manager=m))


# ------------------------------------------------------------------------------ §5.1, §5.2
def test_t1_store_root_resolution_order(tmp_path):
    env = {"AEROFORGE_COMPONENTS_DIR": str(tmp_path / "explicit"), "XDG_DATA_HOME": "/xdg"}
    # 1. the variable wins, in a checkout too
    assert default_root(env, in_checkout=True) == tmp_path / "explicit"
    # 2. a source checkout (this one) uses <repo>/.tools/components
    repo = Path(__file__).resolve().parents[1]
    assert default_root({}) == repo / ".tools" / "components"
    # 3. app local data dir per OS (Tauri app_local_data_dir, identifier org.aeroforge.desktop)
    home = Path("/home/u")
    assert default_root({}, platform="darwin", home=home, in_checkout=False) == (
        home / "Library" / "Application Support" / "org.aeroforge.desktop" / "components")
    # an absolute path of the host running the test ("/xdg" has no drive on Windows, so it
    # is not absolute there and would be ignored as a relative XDG_DATA_HOME)
    xdg = tmp_path / "xdg"
    assert default_root({"XDG_DATA_HOME": str(xdg)}, platform="linux", home=home,
                        in_checkout=False) == xdg / "org.aeroforge.desktop" / "components"
    assert default_root({}, platform="linux", home=home, in_checkout=False) == (
        home / ".local" / "share" / "org.aeroforge.desktop" / "components")
    w = default_root({"LOCALAPPDATA": r"C:\Users\u\AppData\Local"}, platform="win32", home=home,
                     in_checkout=False)
    assert str(w).replace("\\", "/").endswith("AppData/Local/org.aeroforge.desktop/components")
    assert "Roaming" not in str(w)


def test_t2_store_layout_matches_the_design(tmp_path, ca):
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    proj = tmp_path / "proj"
    proj.mkdir()
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
    lock_component(m, proj, "fakesolver")
    assert json.loads((store / "store.json").read_text()) == {
        "format": "aeroforge.components.store", "layout_version": 1}
    for rel in (".lock", "trust/index-state.json",
                f"index/{pub.source}/index.json", f"index/{pub.source}/index.json.minisig",
                "installed/fakesolver/1.2.0+1.json", "projects.json", "log.jsonl"):
        assert (store / rel).is_file(), rel
    sha = rec["artifact"]["sha256"]
    assert (store / "objects" / "sha256" / sha).is_dir()  # content-addressed by artifact hash
    assert rec["object"] == f"sha256/{sha}"
    cached = [p for p in (store / "artifacts").rglob("*") if p.is_file()
              and not p.name.endswith(".minisig")]
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in cached] == [sha]
    # §5.2: verified artifact archives are kept under their signed file name, with signature,
    # in a directory named by their content hash (issue #106)
    assert (store / "artifacts" / sha / rec["artifact"]["name"]).is_file()
    assert (store / "artifacts" / sha / f"{rec['artifact']['name']}.minisig").is_file()
    assert not any((store / "txn").iterdir()) and not any((store / "downloads").iterdir())
    st = json.loads((store / "trust" / "index-state.json").read_text())
    assert pub.source in json.dumps(st)


# --------------------------------------------------------------------------------------- §5.5
def _three_versions(tmp_path: Path, ca: ThrowawayCA):
    pub = Publisher(tmp_path)
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        for v in ("1.0.0", "1.1.0", "1.2.0"):
            m.install("fakesolver", v)
    return pub, m, store


def test_g1_install_and_remove_never_collect_garbage(tmp_path, ca):
    """§5.5: garbage collection runs only on the explicit gc command."""
    _pub, m, store = _three_versions(tmp_path, ca)
    arts_before = sorted(p.name for p in (store / "artifacts").rglob("*") if p.is_file())
    assert [r["version"] for r in m.installed()] == ["1.0.0", "1.1.0", "1.2.0"]
    m.remove("fakesolver", "1.1.0")
    assert [r["version"] for r in m.installed()] == ["1.0.0", "1.2.0"]
    arts_after = sorted(p.name for p in (store / "artifacts").rglob("*") if p.is_file())
    assert arts_after == arts_before  # cached artifacts stay until gc


def test_g2_gc_removes_cached_artifacts_of_removed_components(tmp_path, ca):
    pub, m, store = _three_versions(tmp_path, ca)
    m.remove("fakesolver", "1.1.0")
    r11 = next(a for a in pub.manifests if a["version"] == "1.1.0")["artifacts"][0]
    have = {hashlib.sha256(p.read_bytes()).hexdigest() for p in (store / "artifacts").rglob("*")
            if p.is_file() and not p.name.endswith(".minisig")}
    assert r11["sha256"] in have
    m.gc()
    have = {hashlib.sha256(p.read_bytes()).hexdigest() for p in (store / "artifacts").rglob("*")
            if p.is_file() and not p.name.endswith(".minisig")}
    assert r11["sha256"] not in have
    # gc keeps the newest version (and its artifact: repair, export-bundle); 1.0.0 is unpinned
    # and superseded, so it goes too
    assert [r["version"] for r in m.installed()] == ["1.2.0"]
    r12 = next(a for a in pub.manifests if a["version"] == "1.2.0")["artifacts"][0]
    assert have == {r12["sha256"]}


def test_g3_g4_a_project_whose_directory_is_missing_still_protects_its_pins(tmp_path, ca):
    _pub, m, _store = _three_versions(tmp_path, ca)
    proj = tmp_path / "drive" / "proj"
    proj.mkdir(parents=True)
    lock_component(m, proj, "fakesolver", "1.1.0")
    with pytest.raises(UsageError):  # G4: remove refuses a pinned version ...
        m.remove("fakesolver", "1.1.0")
    (tmp_path / "drive").rename(tmp_path / "unmounted")  # the whole directory disappears
    plan = m.gc(dry_run=True)
    assert "fakesolver@1.1.0+1" not in plan["versions"]
    plan = m.gc(dry_run=True, forget_missing=True)
    assert "fakesolver@1.1.0+1" in plan["versions"]
    m.remove("fakesolver", "1.1.0", force=True)  # ... unless --force
    assert "1.1.0" not in [r["version"] for r in m.installed()]


def test_g5_an_unreadable_record_makes_gc_delete_nothing_but_the_trash(tmp_path, ca, capsys):
    pub, m, store = _three_versions(tmp_path, ca)
    m.remove("fakesolver", "1.1.0")  # leaves an unused cached artifact
    (store / "trash" / "leftover").mkdir()
    (store / "trash" / "leftover" / "f").write_bytes(b"x")
    rec = store / "installed" / "fakesolver" / "1.0.0+1.json"
    rec.write_bytes(b"{damaged")
    before_objects = sorted(p.name for p in (store / "objects" / "sha256").iterdir())
    before_arts = sorted(p.name for p in (store / "artifacts").rglob("*") if p.is_file())
    rc = main(["gc", "--root", str(store), "--trust-root", str(pub.trust_file)])
    out = capsys.readouterr()
    assert rc == 1
    assert "1.0.0+1.json" in out.out + out.err
    assert sorted(p.name for p in (store / "objects" / "sha256").iterdir()) == before_objects
    assert sorted(p.name for p in (store / "artifacts").rglob("*") if p.is_file()) == before_arts
    assert not any((store / "trash").iterdir())  # the trash alone is emptied
    plan = m.gc()
    assert plan["unreadable_records"] and plan["versions"] == [] and plan["artifacts"] == []


def test_l1_lock_decides_and_unpinned_use_is_reported(tmp_path, ca):
    """§5.5: the lock decides the version; if it is not installed the error says exactly what
    to install; without a lock the highest installed version is used and reported unpinned."""
    _pub, m, _store = _three_versions(tmp_path, ca)
    proj = tmp_path / "proj"
    proj.mkdir()
    r = resolve(m, "fakesolver", proj)
    assert r.record["version"] == "1.2.0" and r.pinned is False
    assert component_provenance(r)["pinned_by_lock"] is False
    lock_component(m, proj, "fakesolver", "1.0.0")
    r = resolve(m, "fakesolver", proj)
    assert r.record["version"] == "1.0.0" and r.pinned is True
    exe = find_executable("fakesolver", project_dir=proj, manager=m)
    assert "FAKESOLVER Version 1.0.0" in _run(exe)
    m.remove("fakesolver", "1.0.0", force=True)
    with pytest.raises(ComponentError, match=r"install fakesolver@1\.0\.0\+1"):
        resolve(m, "fakesolver", proj)


# ------------------------------------------------------------------- path confinement (P1)
def test_p1_find_executable_is_inside_the_store_and_ignores_path(tmp_path, ca, monkeypatch):
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        m.install("fakesolver")
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "fakesolver").write_text("#!/bin/sh\necho DECOY\n")
    (decoy / "fakesolver").chmod(0o755)
    monkeypatch.setenv("PATH", f"{decoy}")
    exe = find_executable("fakesolver", manager=m)
    assert exe.is_absolute()
    assert (store / "objects").resolve() in exe.resolve().parents
    assert "DECOY" not in _run(exe)


@pytest.mark.parametrize("rel", ["../../../bin/sh", "/bin/sh", "bin/../../x", "C:/x", r"bin\x"])
def test_p1_entry_points_outside_the_tree_are_refused_before_install(tmp_path, ca, rel):
    pub = Publisher(tmp_path)
    pub.add_solver()
    raw = pub.publish(1)
    # the publisher refuses such a manifest, so forge the signed index by hand
    doc = json.loads(raw)
    doc["components"][0]["entry_points"] = {"executables": {"fakesolver": rel}}
    raw = json.dumps(doc).encode()
    (pub.out / "index.json").write_bytes(raw)
    (pub.out / "index.json.minisig").write_bytes(sign_detached(raw, pub.signing_keys))
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        with pytest.raises(ComponentError):
            m.refresh()
            m.install("fakesolver")
    assert not (tmp_path / "store" / "installed" / "fakesolver").exists()


# ------------------------------------------------------------------------- §5.3 (T12)
def test_t12_second_concurrent_installer_finds_it_installed(tmp_path, ca):
    """§5.3: two processes installing at once serialise on the lock; the second finds the
    component installed and reports it unchanged."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        script = tmp_path / "inst.py"
        script.write_text(
            "import json, ssl\n"
            "from pathlib import Path\n"
            "from aeroforge.components.manager import ComponentManager\n"
            f"ctx = ssl.create_default_context(cafile={str(ca.ca_pem)!r})\n"
            f"m = ComponentManager(Path({str(store)!r}), trust_root=Path({str(pub.trust_file)!r}),"
            " ssl_context=ctx)\n"
            "rec = m.install('fakesolver')\n"
            "print(json.dumps({'install_id': rec.get('install_id')}))\n")
        procs = [subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for _ in range(2)]
        outs = [p.communicate(timeout=120) for p in procs]
    for p, (_o, e) in zip(procs, outs, strict=True):
        assert p.returncode == 0, e
    ids = {json.loads(o.strip().splitlines()[-1])["install_id"] for o, _ in outs}
    assert len(ids) == 1  # one install; the other reported the same record
    assert len(m.installed("fakesolver")) == 1
