"""Wheel sets, Python activation, project locks, provenance and external tools (design §5.5, §6, §8.3)."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components import activate_python, component_provenance, find_executable, resolve
from aeroforge.components.errors import ConflictError, NotFoundError, VerificationError
from aeroforge.components.lockfile import lock_component, read_lock
from aeroforge.components.runtime import _ACTIVE, _ACTIVE_COMPONENTS


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


@pytest.fixture
def clean_activation():
    saved_path = list(sys.path)
    yield
    sys.path[:] = saved_path
    _ACTIVE.clear()
    _ACTIVE_COMPONENTS.clear()
    for mod in [m for m in sys.modules if m.startswith(("afdemo", "afother"))]:
        del sys.modules[mod]


def test_wheelset_install_and_activate(tmp_path: Path, ca: ThrowawayCA, clean_activation: None) -> None:
    pub = Publisher(tmp_path)
    pub.add_wheelset("pywheels", dists=[("afdemo", "0.1.0", "VALUE = 'from the store'\n")])
    pub.add_wheelset("pyrival", dists=[("afdemo", "0.2.0", "VALUE = 'other'\n")])
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        rec = m.install("pywheels")
        m.install("pyrival")
    assert rec["python"]["distributions"] == [{"name": "afdemo", "version": "0.1.0"}]
    with pytest.raises(ImportError):
        importlib.import_module("afdemo")
    r = activate_python("pywheels", manager=m, runtime_dists={})
    mod = importlib.import_module("afdemo")
    assert mod.VALUE == "from the store"
    assert Path(mod.__file__).is_relative_to(tmp_path / "store" / "objects")
    assert activate_python("pywheels", manager=m, runtime_dists={}) == r  # idempotent
    with pytest.raises(ConflictError, match="afdemo"):
        activate_python("pyrival", manager=m, runtime_dists={})
    # importing wrote __pycache__ into the tree; that is not a modification of the component
    assert list((tmp_path / "store" / "objects").rglob("*.pyc"))
    assert m.verify("pywheels")[0].status == "ok"
    # but a changed module is
    Path(mod.__file__).write_text("VALUE = 'tampered'\n")
    assert m.verify("pywheels")[0].status == "modified"


def test_activation_refuses_runtime_version_clash(tmp_path: Path, ca: ThrowawayCA,
                                                  clean_activation: None) -> None:
    pub = Publisher(tmp_path)
    pub.add_wheelset("pywheels", dists=[("afother", "1.0.0", "X = 1\n")])
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("pywheels")
    with pytest.raises(ConflictError, match=r"runtime has 2\.0\.0"):
        activate_python("pywheels", manager=m, runtime_dists={"afother": "2.0.0"})


def test_wheel_record_tamper_detected(tmp_path: Path, ca: ThrowawayCA) -> None:
    """A wheel whose RECORD does not match its contents is refused (signed set or not)."""
    from components_helpers import make_wheel

    from aeroforge.components.wheels import install_wheelset

    stage = tmp_path / "stage"
    (stage / "wheels").mkdir(parents=True)
    whl = make_wheel(stage / "wheels", "afdemo", "0.1.0", "A = 1\n")
    tampered = stage / "wheels" / "t.whl"
    with zipfile.ZipFile(whl) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename.endswith("__init__.py"):
                data = b"A = 2  # changed\n"
            zout.writestr(info, data)
    shutil.move(tampered, whl)
    import hashlib
    import json

    (stage / "wheelset.json").write_text(json.dumps({
        "format": "aeroforge.wheelset", "python": {},
        "wheels": [{"file": whl.name, "name": "afdemo", "version": "0.1.0",
                    "sha256": hashlib.sha256(whl.read_bytes()).hexdigest(),
                    "size": whl.stat().st_size}]}))
    tree = tmp_path / "tree"
    tree.mkdir()
    with pytest.raises(VerificationError, match="RECORD"):
        install_wheelset(stage, tree, max_bytes=10**6)


def _notices_stage(tmp_path: Path) -> Path:
    import hashlib
    import json

    from components_helpers import make_wheel

    stage = tmp_path / "stage"
    (stage / "wheels").mkdir(parents=True)
    whl = make_wheel(stage / "wheels", "afdemo", "0.1.0", "A = 1\n")
    (stage / "wheelset.json").write_text(json.dumps({
        "format": "aeroforge.wheelset", "python": {},
        "wheels": [{"file": whl.name, "name": "afdemo", "version": "0.1.0",
                    "sha256": hashlib.sha256(whl.read_bytes()).hexdigest(), "size": whl.stat().st_size}]}))
    (stage / "NOTICES" / "texts").mkdir(parents=True)
    (stage / "NOTICES" / "NOTICES.md").write_text("# notices\n")
    (stage / "NOTICES" / "texts" / "LICENSE").write_text("licence text\n")
    return stage


def test_wheelset_notices_are_installed_next_to_site_packages(tmp_path: Path) -> None:
    """A wheel set's NOTICES/ (build.notices) is copied unchanged into the component tree and
    counts towards the signed installed size; a link or an oversized set is refused."""
    from aeroforge.components.errors import UnsafeArchiveError
    from aeroforge.components.wheels import install_wheelset

    stage = _notices_stage(tmp_path)
    tree = tmp_path / "tree"
    tree.mkdir()
    install_wheelset(stage, tree, max_bytes=10**6)
    assert (tree / "NOTICES" / "NOTICES.md").read_text() == "# notices\n"
    assert (tree / "NOTICES" / "texts" / "LICENSE").read_text() == "licence text\n"
    assert (tree / "site-packages" / "afdemo" / "__init__.py").is_file()

    members = sum(i.file_size for i in zipfile.ZipFile(next((stage / "wheels").glob("*.whl"))).infolist())
    tree2 = tmp_path / "tree2"
    tree2.mkdir()
    with pytest.raises(UnsafeArchiveError, match="signed installed size"):
        install_wheelset(stage, tree2, max_bytes=members + 5)  # the wheel fits, the notices do not

    (stage / "NOTICES" / "link").symlink_to(stage / "wheelset.json")
    tree3 = tmp_path / "tree3"
    tree3.mkdir()
    with pytest.raises(UnsafeArchiveError, match="not a regular file"):
        install_wheelset(stage, tree3, max_bytes=10**6)


def test_project_lock_resolution_and_provenance(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.0.0")
    pub.add_solver("fakesolver", "2.0.0")
    pub.publish(1)
    proj = tmp_path / "proj"
    proj.mkdir()
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver", "1.0.0")
        m.install("fakesolver", "2.0.0")
    # unpinned: newest installed
    assert resolve(m, "fakesolver", proj).record["version"] == "2.0.0"
    lock_component(m, proj, "fakesolver", "1.0.0")
    r = resolve(m, "fakesolver", proj)
    assert r.pinned and r.record["version"] == "1.0.0"
    exe = find_executable("fakesolver", project_dir=proj, manager=m)
    assert r.tree is not None and exe.is_relative_to(r.tree)
    prov = component_provenance(r)
    assert prov["version"] == "1.0.0" and prov["pinned_by_lock"] is True
    assert prov["artifact_sha256"] == r.record["artifact"]["sha256"]
    assert prov["trust_root"] == "override"
    lock = read_lock(proj / "components.lock.json")
    assert list(lock["components"]["fakesolver"]["artifacts"].values()) == [prov["artifact_sha256"]]
    # the pinned version is removed (forced): resolution says exactly what to install
    m.remove("fakesolver", "1.0.0", force=True)
    with pytest.raises(NotFoundError, match=r"install fakesolver@1\.0\.0\+1"):
        resolve(m, "fakesolver", proj)
    # a lock pinning another artifact for this platform is refused
    lock_component(m, proj, "fakesolver", "2.0.0")
    doc = read_lock(proj / "components.lock.json")
    plat = next(iter(doc["components"]["fakesolver"]["artifacts"]))
    doc["components"]["fakesolver"]["artifacts"][plat] = "f" * 64
    import json

    (proj / "components.lock.json").write_text(json.dumps(doc))
    with pytest.raises(VerificationError, match="differs from the artifact pinned"):
        resolve(m, "fakesolver", proj)


def test_register_external_tool(tmp_path: Path, ca: ThrowawayCA) -> None:
    from components_helpers import OTHER_PLATFORM

    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0", platforms=[OTHER_PLATFORM],
                   guidance={"default": ["Build from source, then register it."]})
    pub.publish(1)
    tool = tmp_path / "usertools" / "fakesolver"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\necho 'FAKESOLVER Version 1.2.0'\n")
    tool.chmod(0o755)
    wrong = tmp_path / "usertools" / "old"
    wrong.write_text("#!/bin/sh\necho 'FAKESOLVER Version 0.9'\n")
    wrong.chmod(0o755)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
    with pytest.raises(VerificationError, match="expects"):
        m.register_external("fakesolver", wrong)
    with pytest.raises(Exception, match="absolute path"):
        m.register_external("fakesolver", Path("fakesolver"))
    rec = m.register_external("fakesolver", tool)
    assert rec["origin"] == "external" and rec["external"]["detected_version"] == "1.2.0"
    assert find_executable("fakesolver", manager=m) == tool.resolve()
    prov = component_provenance(resolve(m, "fakesolver"))
    assert prov["external"]["sha256"] == rec["external"]["sha256"]
    assert m.verify()[0].status == "ok"
    tool.write_text("#!/bin/sh\necho 'FAKESOLVER Version 1.2.0'\n# changed\n")
    assert m.verify()[0].status == "modified"
    os.unlink(tool)
    assert m.verify()[0].status == "missing"
