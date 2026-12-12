"""Airfoil and geometry import through the service, the HTTP API and the agent tools (MCP),
issues #56 and #57: content-only HTTP, path scoping for agents, limits, error typing, temp-file
cleanup and store provenance."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

import anyio
import pytest
import service_toy_plugins as TP
from api_client import api_client
from mcp import Client

from aeroforge.ai.config import Limits as AiLimits
from aeroforge.ai.session import AgentSession
from aeroforge.geometry.cad import cad_available
from aeroforge.io.safety import Limits
from aeroforge.mcp.server import build_server
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import (
    ImportFailedError,
    ImportLimitError,
    InvalidRequestError,
    NotFoundError,
    PathNotAllowedError,
    PermissionDeniedError,
    UnsafeImportError,
)
from aeroforge.service.importing import (
    DEFAULT_MAX_UPLOAD_BYTES,
    MAX_UPLOAD_FILES,
    check_root,
    resolve_import_path,
)
from aeroforge.service.tools import AgentGateway, AgentPermissions

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "tests" / "data" / "geometry_import"
AVL = D / "avl"
AIRFOIL = ROOT / "tests" / "fixtures" / "airfoil_import" / "selig_naca2412.dat"
needs_cad = pytest.mark.skipif(not cad_available(), reason="optional 'cad' extra (OCP) not installed")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def avl_files() -> list[dict[str, str]]:
    return [{"name": n, "content_base64": b64((AVL / n).read_bytes())}
            for n in ("trainer.avl", "trainer.mass", "af4415.dat")]


@pytest.fixture(autouse=True)
def private_tmp(tmp_path, monkeypatch):
    """Every temporary file of the import (staging, CAD worker) goes here, so the tests can
    check that nothing is left behind."""
    d = tmp_path / "systmp"
    d.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(d))
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(tmp_path / "state"))
    return d


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def alice(svc):
    return svc.local_session("alice")


@pytest.fixture
def empty(svc, alice):
    return svc.create_project("Empty", by=alice)["id"]


def leftovers(d: Path) -> list[str]:
    return sorted(str(p.relative_to(d)) for p in d.rglob("*"))


# =========================================================================================
# service: geometry
# =========================================================================================
def test_geometry_upload_becomes_a_draft_revision_with_provenance(svc, alice, empty, private_tmp):
    events = []
    svc.bus.subscribe(events.append)
    out = svc.import_geometry(empty, by=alice, files=avl_files())
    rev = out["revision"]
    assert out["status"] == "draft" and rev["status"] == "draft" and rev["approval"] is None
    assert rev["author"] == "alice" and rev["author_kind"] == "human"
    assert rev["is_head"] and svc.head_of(empty) == rev["id"]  # a human's import moves the head
    assert out["tier"] == "parametric" and rev["message"] == "Import trainer.avl (avl)"
    # provenance: source hash, importer version, referenced files, warnings
    sha = hashlib.sha256((AVL / "trainer.avl").read_bytes()).hexdigest()
    assert out["provenance"]["sha256"] == sha
    assert out["provenance"]["importer"] == "aeroforge.io.avl/1"
    assert {r["reference"] for r in out["provenance"]["referenced_files"]} == {
        "trainer.mass", "af4415.dat"}
    assert out["warnings"] == out["report"]["warnings"]
    # the store keeps byte-exact copies and the report; the report names no temporary path
    root = svc.projects_dir / empty
    assert out["import_dir"] == f"imports/{sha}"
    for rel, name in zip(out["stored_files"], ("trainer.avl", "trainer.mass", "af4415.dat"),
                         strict=True):
        assert (root / rel).read_bytes() == (AVL / name).read_bytes()
    report = json.loads((root / out["report_file"]).read_text())
    assert report["provenance"]["path"] == f"imports/{sha}/trainer.avl"
    assert {r["path"] for r in report["provenance"]["referenced_files"]} == {
        f"imports/{sha}/trainer.mass", f"imports/{sha}/af4415.dat"}
    assert str(private_tmp) not in json.dumps(report) and "aeroforge-upload" not in json.dumps(report)
    # the revision went through the store: the model is readable and the log records it
    model = svc.get_model(empty)["model"]
    assert set(model["geometry"]["wings"]) >= {"Wing", "Horizontal_Stab"}
    log = [json.loads(line) for line in (root / "log.jsonl").read_text().splitlines()]
    imp = [e for e in log if e.get("event") == "geometry_imported"]
    assert len(imp) == 1 and imp[0]["sha256"] == sha and imp[0]["revision"] == rev["id"]
    assert [e["type"] for e in events][:2] == ["revision.created", "head.moved"]
    assert leftovers(private_tmp) == []  # the staging directory is gone


def test_agent_geometry_import_is_a_draft_that_never_moves_the_head(svc, alice, empty):
    head = svc.import_geometry(empty, by=alice, files=avl_files())["revision"]["id"]
    out = svc.import_geometry(empty, by=svc.agent("bot"), files=avl_files(),
                              options={"name": "agent copy"}, message="agent import")
    rev = out["revision"]
    assert rev["author_kind"] == "ai_agent" and rev["status"] == "draft"
    assert not rev["is_head"] and svc.head_of(empty) == head
    assert rev["message"] == "agent import"


def test_failed_import_cleans_up_and_commits_nothing(svc, alice, empty, private_tmp):
    bad = [{"name": "plane.avl", "text": "not an avl file\n"}]
    with pytest.raises(ImportFailedError) as ei:
        svc.import_geometry(empty, by=alice, files=bad, options={"units": "m"})
    assert ei.value.status == 422 and ei.value.code == "import_failed"
    assert svc.list_revisions(empty) == []
    assert not (svc.projects_dir / empty / "imports").exists()
    assert leftovers(private_tmp) == []


def test_service_refuses_paths_by_default(svc, alice, empty, tmp_path):
    f = tmp_path / "plane.avl"
    f.write_bytes((AVL / "trainer.avl").read_bytes())
    with pytest.raises(PathNotAllowedError) as ei:
        svc.import_geometry(empty, by=alice, path=str(f))
    assert ei.value.status == 403 and ei.value.code == "path_not_allowed"
    with pytest.raises(PathNotAllowedError):  # also when content is sent alongside
        svc.import_geometry(empty, by=alice, path=str(f), files=avl_files())
    with pytest.raises(PathNotAllowedError):
        svc.import_airfoil({"path": str(AIRFOIL)}, by=alice)


@pytest.mark.parametrize("name", ["../plane.avl", "sub/plane.avl", "sub\\plane.avl", ".hidden",
                                  "..", "nul\x00.avl", "CON.avl", "trailing.", " lead.avl",
                                  "c:plane.avl"])
def test_upload_names_must_be_plain_file_names(svc, alice, empty, name, private_tmp):
    with pytest.raises(InvalidRequestError):
        svc.import_geometry(empty, by=alice, files=[{"name": name, "text": "x"}])
    assert leftovers(private_tmp) == []


def test_upload_names_unique_ignoring_case_and_normalisation(svc, alice, empty):
    with pytest.raises(InvalidRequestError, match="twice"):
        svc.import_geometry(empty, by=alice, files=[{"name": "A.dat", "text": "x"},
                                                    {"name": "a.dat", "text": "y"}])
    with pytest.raises(InvalidRequestError, match="twice"):  # é precomposed vs combining
        svc.import_geometry(empty, by=alice, files=[{"name": "é.dat", "text": "x"},
                                                    {"name": "é.dat", "text": "y"}])


def test_upload_limits_are_typed(tmp_path, private_tmp):
    s = AeroForgeService(tmp_path / "h2", plugins=TP.plugins(), max_upload_bytes=1000)
    me = s.local_session("alice")
    pid = s.create_project("P", by=me)["id"]
    for files in ([{"name": "a.avl", "text": "x" * 1001}],
                  [{"name": "a.avl", "content_base64": b64(b"x" * 1001)}],
                  [{"name": "a.avl", "text": "x" * 600}, {"name": "b.dat", "text": "y" * 401}],
                  [{"name": f"f{i}.dat", "text": ""} for i in range(MAX_UPLOAD_FILES + 1)]):
        with pytest.raises(ImportLimitError) as ei:
            s.import_geometry(pid, by=me, files=files)
        assert ei.value.status == 413 and ei.value.code == "limit_exceeded"
    with pytest.raises(ValueError):
        AeroForgeService(tmp_path / "h3", plugins=TP.plugins(), max_upload_bytes=2**40)
    assert leftovers(private_tmp) == []


def test_upload_limits_are_the_importer_limits():
    assert DEFAULT_MAX_UPLOAD_BYTES == Limits().max_file_bytes <= Limits().max_binary_bytes
    assert MAX_UPLOAD_FILES == Limits().max_referenced_files + 1


def test_importer_count_limits_apply_and_are_typed(svc, alice, empty, monkeypatch):
    # the service uses the importers' own limits (aeroforge.io.Limits); a 12-triangle box
    # against max_triangles=5 must be refused as limit_exceeded (413), not stored
    import aeroforge.io.api as api

    monkeypatch.setattr(api, "DEFAULT_LIMITS", Limits(max_triangles=5))
    stl = (D / "reference" / "box_mm_binary.stl").read_bytes()
    with pytest.raises(ImportLimitError) as ei:
        svc.import_geometry(empty, by=alice, files=[{"name": "box.stl", "content_base64": b64(stl)}],
                            options={"units": "mm"})
    assert ei.value.code == "limit_exceeded"
    assert svc.list_revisions(empty) == []


def test_unsafe_references_are_typed(svc, alice, empty):
    avl = (AVL / "trainer.avl").read_text().replace("af4415.dat", "/etc/hosts")
    files = [{"name": "trainer.avl", "text": avl},
             {"name": "trainer.mass", "content_base64": b64((AVL / "trainer.mass").read_bytes())}]
    with pytest.raises(UnsafeImportError) as ei:
        svc.import_geometry(empty, by=alice, files=files)
    assert ei.value.code == "unsafe_input" and ei.value.status == 422


def test_options_that_widen_safety_rules_are_not_offered(svc, alice, empty):
    for bad in ({"allow_outside_paths": True}, {"mass_file": "/etc/hosts"},
                {"airfoil_files": "/"}, {"limits": {}}, {"frame": "z_up"}, {"mass": -1}):
        with pytest.raises(InvalidRequestError):
            svc.import_geometry(empty, by=alice, files=avl_files(), options=bad)


@needs_cad
def test_step_upload_runs_in_the_cad_worker_and_cleans_up(svc, alice, empty, private_tmp):
    step = (D / "reference" / "box_mm.step").read_bytes()
    out = svc.import_geometry(empty, by=alice, options={"units": "mm"},
                              files=[{"name": "box.step", "content_base64": b64(step)}])
    assert out["tier"] == "reference" and out["revision"]["status"] == "draft"
    model = svc.get_model(empty)["model"]
    (ref,) = model["geometry"]["reference_geometry"].values()
    assert ref["file"] == out["stored_files"][0]  # points at the stored copy, not the upload
    report = (svc.projects_dir / empty / out["report_file"]).read_text()
    assert str(private_tmp) not in report and "aeroforge-upload" not in report
    assert leftovers(private_tmp) == []  # staging and the worker's directory are gone


@needs_cad
def test_cad_worker_timeout_is_typed(svc, alice, empty, monkeypatch, private_tmp):
    import aeroforge.io.api as api

    monkeypatch.setattr(api, "DEFAULT_LIMITS", Limits(cad_timeout_s=0.05))
    step = (D / "reference" / "box_mm.step").read_bytes()
    with pytest.raises(ImportFailedError, match="longer than"):
        svc.import_geometry(empty, by=alice, options={"units": "mm"},
                            files=[{"name": "box.step", "content_base64": b64(step)}])
    assert svc.list_revisions(empty) == [] and leftovers(private_tmp) == []


# =========================================================================================
# service: airfoil
# =========================================================================================
def test_airfoil_import_content_and_error_typing(svc, alice):
    data = AIRFOIL.read_bytes()
    out = svc.import_airfoil({"content_base64": b64(data), "filename": "n2412.dat"}, by=alice)
    assert out["schema"] == "aeroforge.airfoil_import/1"
    assert out["result"]["sha256"] == hashlib.sha256(data).hexdigest()
    assert out["result"]["source"] == "n2412.dat"
    assert svc.import_airfoil({"text": data.decode()}, by=svc.agent())["definition"] == (
        out["definition"])
    with pytest.raises(ImportFailedError) as ei:
        svc.import_airfoil({"text": "NACA 0012\n1 0\n0 0\n1 0\n"}, by=alice)
    assert ei.value.code == "import_failed" and ei.value.details["import_code"]
    with pytest.raises(ImportLimitError) as ei:
        svc.import_airfoil({"content_base64": b64(b"0 0\n" * 1_000_000)}, by=alice)
    assert ei.value.status == 413
    with pytest.raises(InvalidRequestError) as ei:
        svc.import_airfoil({"text": "x", "content_base64": "eA=="}, by=alice)
    assert type(ei.value) is InvalidRequestError


# =========================================================================================
# path scoping (agents)
# =========================================================================================
@pytest.fixture
def area(tmp_path):
    root = tmp_path / "approved"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "wing.dat").write_text("x")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.dat").write_text("s")
    return root, outside


def _case_insensitive(d: Path) -> bool:
    return (d.parent / d.name.swapcase()).exists()


def test_paths_inside_roots_are_resolved(area):
    root, _ = area
    want = (root / "sub" / "wing.dat").resolve()
    assert resolve_import_path("sub/wing.dat", [root]) == want
    assert resolve_import_path(str(root / "sub" / "wing.dat"), [root]) == want
    with pytest.raises(NotFoundError):  # inside the roots: existence may be reported
        resolve_import_path("sub/missing.dat", [root])


@pytest.mark.parametrize("raw", ["../outside/secret.dat", "sub/../../outside/secret.dat",
                                 "sub/../wing.dat", "sub\\..\\..\\outside\\secret.dat"])
def test_traversal_is_refused_even_when_it_would_stay_inside(area, raw):
    root, _ = area
    with pytest.raises(PathNotAllowedError, match=r"'\.\.'"):
        resolve_import_path(raw, [root])


def test_absolute_paths_outside_roots_are_refused_without_existence_oracle(area):
    root, outside = area
    for raw in (str(outside / "secret.dat"), str(outside / "missing.dat"), "/etc/hosts"):
        with pytest.raises(PathNotAllowedError):
            resolve_import_path(raw, [root])


def test_sibling_with_the_roots_name_as_prefix_is_outside(area):
    root, _ = area
    evil = root.parent / (root.name + "-evil")
    evil.mkdir()
    (evil / "x.dat").write_text("x")
    with pytest.raises(PathNotAllowedError):
        resolve_import_path(str(evil / "x.dat"), [root])


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_escapes_are_refused(area):
    root, outside = area
    (root / "link.dat").symlink_to(outside / "secret.dat")
    (root / "linkdir").symlink_to(outside, target_is_directory=True)
    (root / "inner.dat").symlink_to(root / "sub" / "wing.dat")
    for raw in ("link.dat", "linkdir/secret.dat", str(root / "linkdir" / "secret.dat")):
        with pytest.raises(PathNotAllowedError):
            resolve_import_path(raw, [root])
    # a link that stays inside is followed
    assert resolve_import_path("inner.dat", [root]) == (root / "sub" / "wing.dat").resolve()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlinked_root_is_honoured(area, tmp_path):
    root, _ = area
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    assert resolve_import_path(str(root / "sub" / "wing.dat"), [alias]) == (
        root / "sub" / "wing.dat").resolve()


def test_case_variants_follow_the_file_system(area):
    """On a case-insensitive file system (macOS default) another spelling of the root is the
    same directory and is accepted; another spelling of a *denied* area is still denied. On a
    case-sensitive one the variant is a different (missing) path."""
    root, _ = area
    variant = root.parent / root.name.upper() / "SUB" / "WING.DAT"
    if _case_insensitive(root):
        assert resolve_import_path(str(variant), [root]).samefile(root / "sub" / "wing.dat")
    else:
        with pytest.raises(PathNotAllowedError):
            resolve_import_path(str(variant), [root])


def test_case_variant_of_the_home_is_still_refused(tmp_path):
    home = tmp_path / "approved" / "home"
    (home / "projects" / "p").mkdir(parents=True)
    (home / "config.json").write_text("{}")
    root = tmp_path / "approved"
    variant = str(root / "HOME" / "CONFIG.JSON")
    if _case_insensitive(home):
        with pytest.raises(PathNotAllowedError, match="home"):
            resolve_import_path(variant, [root], home=home)
    else:
        with pytest.raises(NotFoundError):
            resolve_import_path(variant, [root], home=home)
    with pytest.raises(PathNotAllowedError, match="home"):
        resolve_import_path(str(home / "config.json"), [root], home=home)
    # the importing project's own folder is the one exception
    (home / "projects" / "p" / "wing.dat").write_text("x")
    assert resolve_import_path(str(home / "projects" / "p" / "wing.dat"), [root], home=home,
                               project_root=home / "projects" / "p").name == "wing.dat"


def test_state_dir_and_hidden_files_are_refused(area, monkeypatch):
    root, _ = area
    state = root / "state"
    (state / "server").mkdir(parents=True)
    (state / "server" / "api-token-47610").write_text("tok")
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(state))
    with pytest.raises(PathNotAllowedError, match="state"):
        resolve_import_path("state/server/api-token-47610", [root])
    (root / ".ssh").mkdir()
    (root / ".ssh" / "id_ed25519").write_text("k")
    (root / ".env").write_text("k")
    for raw in (".ssh/id_ed25519", ".env"):
        with pytest.raises(PathNotAllowedError, match="hidden"):
            resolve_import_path(raw, [root])


@pytest.mark.parametrize("raw", ["", "a\x00b", "file:///etc/hosts", "https://example.com/a.dat"])
def test_nul_and_urls_are_refused(area, raw):
    with pytest.raises(PathNotAllowedError):
        resolve_import_path(raw, [area[0]])


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFOs")
def test_non_regular_files_are_refused(area):
    root, _ = area
    os.mkfifo(root / "pipe.dat")
    with pytest.raises(PathNotAllowedError, match="regular"):
        resolve_import_path("pipe.dat", [root])
    with pytest.raises(PathNotAllowedError, match="regular"):
        resolve_import_path("sub", [root])


def test_no_roots_means_no_paths(area):
    with pytest.raises(PathNotAllowedError):
        resolve_import_path(str(area[0] / "sub" / "wing.dat"), [])


def test_configured_roots_are_validated(tmp_path):
    assert check_root(str(tmp_path)) == str(tmp_path)
    for bad in ("relative/dir", "/", str(tmp_path / ".." / "x"), "a\x00"):
        with pytest.raises(ValueError):
            check_root(bad)
    with pytest.raises(ValueError):
        AgentPermissions(import_roots=["relative"])


# =========================================================================================
# HTTP
# =========================================================================================
@pytest.fixture
def client(svc, alice):
    return api_client(create_app(svc, session=alice))


def test_http_geometry_upload(client, svc, empty, private_tmp):
    r = client.post(f"/api/projects/{empty}/imports", json={"files": avl_files(), "message": "v1"})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["revision"]["status"] == "draft" and out["revision"]["message"] == "v1"
    assert out["revision"]["author_kind"] == "human" and out["revision"]["is_head"]
    assert out["provenance"]["importer"] == "aeroforge.io.avl/1"
    assert leftovers(private_tmp) == []
    # uploads persist only in the project store
    home_files = [p for p in svc.home.rglob("*") if p.is_file()
                  and p.read_bytes() == (AVL / "trainer.avl").read_bytes()]
    assert [p.relative_to(svc.projects_dir / empty).parts[0] for p in home_files] == ["imports"]


def test_http_refuses_paths_with_a_typed_error(client, empty, tmp_path):
    f = tmp_path / "x.avl"
    f.write_text("x")
    for body in ({"path": str(f)}, {"path": str(f), "files": avl_files()},
                 {"path": "trainer.avl"}):
        r = client.post(f"/api/projects/{empty}/imports", json=body)
        assert r.status_code == 403 and r.json()["error"]["code"] == "path_not_allowed", r.text
    r = client.post("/api/airfoils/import", json={"path": str(AIRFOIL)})
    assert r.status_code == 403 and r.json()["error"]["code"] == "path_not_allowed"


def test_http_error_typing(client, empty):
    r = client.post(f"/api/projects/{empty}/imports",
                    json={"files": [{"name": "p.avl", "text": "junk\n"}], "units": "m"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "import_failed"
    r = client.post(f"/api/projects/{empty}/imports",
                    json={"files": [{"name": "../p.avl", "text": "junk\n"}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_request"
    r = client.post(f"/api/projects/{empty}/imports",
                    json={"files": avl_files(), "allow_outside_paths": True})
    assert r.status_code == 422  # not an accepted field
    r = client.post("/api/projects/nope/imports", json={"files": avl_files()})
    assert r.status_code == 404
    r = client.post("/api/airfoils/import", json={"text": AIRFOIL.read_text()})
    assert r.status_code == 200 and r.json()["schema"] == "aeroforge.airfoil_import/1"
    r = client.post("/api/airfoils/import", json={"text": "NACA 0012\n1 0\n0 0\n1 0\n"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "import_failed"


def test_http_body_limits(tmp_path, private_tmp):
    s = AeroForgeService(tmp_path / "h", plugins=TP.plugins(), max_upload_bytes=4000)
    me = s.local_session("alice")
    pid = s.create_project("P", by=me)["id"]
    c = api_client(create_app(s, session=me, max_body_bytes=2000))
    # the import route accepts a body above max_body_bytes (base64 of max_upload_bytes) ...
    files = [{"name": "a.avl", "content_base64": b64(b"x" * 3000)}]
    r = c.post(f"/api/projects/{pid}/imports", json={"files": files, "units": "m"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "import_failed", r.text
    # ... decoded content above max_upload_bytes is a typed 413 from the service ...
    files = [{"name": "a.avl", "content_base64": b64(b"x" * 4001)}]
    r = c.post(f"/api/projects/{pid}/imports", json={"files": files})
    assert r.status_code == 413 and r.json()["error"]["code"] == "limit_exceeded"
    # ... a body above the route's limit is refused by the guard before parsing ...
    big = b64(b"x" * (2 * 1024 * 1024))
    r = c.post(f"/api/projects/{pid}/imports", json={"files": [{"name": "a.avl",
                                                                 "content_base64": big}]})
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
    # ... and the larger limit is for that route only
    r = c.post("/api/projects", json={"name": "x" * 3000})
    assert r.status_code == 413
    r = c.post("/api/airfoils/import", json={"text": "x" * 3000})
    assert r.status_code == 413
    assert leftovers(private_tmp) == []


def test_http_import_still_needs_token_and_json(svc, alice, empty):
    app = create_app(svc, session=alice)
    anon = api_client(app, headers={"Authorization": ""})
    r = anon.post(f"/api/projects/{empty}/imports", json={"files": avl_files()})
    assert r.status_code == 401
    c = api_client(app)
    r = c.post(f"/api/projects/{empty}/imports",
               files={"file": ("trainer.avl", (AVL / "trainer.avl").read_bytes())})
    assert r.status_code == 415  # multipart is not accepted: request bodies stay JSON-only
    assert svc.list_revisions(empty) == []


# =========================================================================================
# MCP and the agent gateway
# =========================================================================================
def mcp(svc, script, **perms):
    gw = AgentGateway(svc, svc.agent("mcp-bot"), AgentPermissions(**perms))
    out = {}

    async def main():
        async with Client(build_server(gw)) as c:
            out["v"] = await script(c)

    anyio.run(main)
    return out["v"]


def call(svc, name, args, **perms):
    async def script(c):
        r = await c.call_tool(name, args)
        return r.is_error, r.structured_content

    return mcp(svc, script, **perms)


def test_mcp_tool_listing(svc):
    async def tools(c):
        return {t.name: t for t in (await c.list_tools()).tools}

    read = mcp(svc, tools, tier="read")
    assert "airfoil_import" in read and "import_geometry" not in read
    prop = mcp(svc, tools, tier="propose")
    ig = prop["import_geometry"]
    assert ig.annotations.read_only_hint is False and "DRAFT" in ig.description
    assert ig.input_schema["required"] == ["project"]
    assert ig.input_schema["additionalProperties"] is False
    assert not {"allow_outside_paths", "mass_file", "airfoil_files", "limits"} & set(
        ig.input_schema["properties"])
    assert read["airfoil_import"].annotations.read_only_hint is True


def test_mcp_geometry_content_import_is_an_agent_draft(svc, alice, empty, private_tmp):
    err, out = call(svc, "import_geometry", {"project": empty, "files": avl_files()})
    assert not err, out
    assert out["revision"]["author_kind"] == "ai_agent" and out["revision"]["author"] == "mcp-bot"
    assert out["revision"]["status"] == "draft" and svc.head_of(empty) is None
    assert leftovers(private_tmp) == []


def test_mcp_geometry_path_scoping(svc, empty, tmp_path):
    proj = svc.projects_dir / empty
    (proj / "incoming").mkdir()
    for n in ("trainer.avl", "trainer.mass", "af4415.dat"):
        (proj / "incoming" / n).write_bytes((AVL / n).read_bytes())
    approved = tmp_path / "approved"
    approved.mkdir()
    for n in ("trainer.avl", "trainer.mass", "af4415.dat"):
        (approved / n).write_bytes((AVL / n).read_bytes())
    # inside the project folder: allowed (relative to it)
    err, out = call(svc, "import_geometry", {"project": empty, "path": "incoming/trainer.avl"})
    assert not err, out
    # outside: refused, typed, with nothing stored
    n = len(svc.list_revisions(empty))
    for path in (str(approved / "trainer.avl"), "../../outside.avl", "/etc/hosts"):
        err, out = call(svc, "import_geometry", {"project": empty, "path": path})
        assert err and out["error"]["code"] == "path_not_allowed", out
    assert len(svc.list_revisions(empty)) == n
    # after the user approves the directory: allowed
    err, out = call(svc, "import_geometry", {"project": empty, "path": str(approved / "trainer.avl")},
                    import_roots=[str(approved)])
    assert not err, out
    # another project's folder is inside the home: refused even when the home is approved
    other = svc.create_project("Other", by=svc.local_session("alice"))["id"]
    (svc.projects_dir / other / "x.avl").write_bytes((AVL / "trainer.avl").read_bytes())
    err, out = call(svc, "import_geometry", {"project": empty,
                                             "path": str(svc.projects_dir / other / "x.avl")},
                    import_roots=[str(svc.home)])
    assert err and out["error"]["code"] == "path_not_allowed"


def test_mcp_geometry_needs_propose_tier_and_allowed_project(svc, empty):
    err, out = call(svc, "import_geometry", {"project": empty, "files": avl_files()}, tier="read")
    assert err and out["error"]["code"] == "permission_denied"
    err, out = call(svc, "import_geometry", {"project": empty, "files": avl_files()},
                    projects=["something-else"])
    assert err and out["error"]["code"] == "permission_denied"
    err, out = call(svc, "import_geometry", {"project": empty, "files": avl_files(),
                                             "allow_outside_paths": True})
    assert err and out["error"]["code"] == "invalid_request"


def test_mcp_airfoil_import(svc, empty, tmp_path):
    text = AIRFOIL.read_text()
    err, out = call(svc, "airfoil_import", {"text": text}, tier="read", projects=[])
    assert not err and out["schema"] == "aeroforge.airfoil_import/1"
    (svc.projects_dir / empty / "n2412.dat").write_text(text)
    err, out = call(svc, "airfoil_import", {"project": empty, "path": "n2412.dat"}, tier="read")
    assert not err, out
    err, out = call(svc, "airfoil_import", {"path": str(AIRFOIL)}, tier="read")
    assert err and out["error"]["code"] == "path_not_allowed"  # no roots without a project
    err, out = call(svc, "airfoil_import", {"path": str(AIRFOIL)}, tier="read",
                    import_roots=[str(AIRFOIL.parent)])
    assert not err, out
    err, out = call(svc, "airfoil_import", {"project": empty, "path": "../../x.dat"}, tier="read")
    assert err and out["error"]["code"] == "path_not_allowed"
    err, out = call(svc, "airfoil_import", {"project": empty, "path": "n2412.dat"}, tier="read",
                    projects=["other"])
    assert err and out["error"]["code"] == "permission_denied"


def test_mcp_cli_import_root_flag(monkeypatch, tmp_path):
    import logging

    import aeroforge.mcp.server as srv

    # main() configures process-wide logging (basicConfig, a filter on every root handler);
    # keep that out of this pytest process, or later tests see a root handler with a filter
    # (verify_web_r7.py::test_h6_info_aeroforge_loggers_have_no_server_handler)
    root = logging.getLogger()
    before = [(h, list(h.filters)) for h in root.handlers]
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    seen = {}
    monkeypatch.setattr(srv, "enter_agent_context", lambda: None)
    monkeypatch.setattr(srv, "_serve", lambda server: None)
    monkeypatch.setattr(srv, "build_server", lambda gw: seen.setdefault("gw", gw))
    try:
        srv.main(["--home", str(tmp_path / "home"), "--import-root", str(tmp_path)])
    finally:
        for h, filters in before:
            h.filters[:] = filters
    assert seen["gw"].permissions.import_roots == [str(tmp_path)]


def test_assistant_sessions_take_import_roots_from_config(svc, tmp_path):
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"import_roots": [str(tmp_path)]}}))
    s = AgentSession(svc, provider="custom", mode="propose", limits=AiLimits())
    assert s.gateway.permissions.import_roots == [str(tmp_path)]
    (svc.home / "config.json").write_text(json.dumps({"agent": {"import_roots": ["relative"]}}))
    s = AgentSession(svc, provider="custom", mode="propose", limits=AiLimits())
    assert s.gateway.permissions.import_roots == []  # an invalid policy approves nothing


def test_gateway_refuses_project_none_only_for_project_tools(svc, empty):
    gw = AgentGateway(svc, svc.agent(), AgentPermissions(tier="propose", projects=[empty]))
    with pytest.raises(PermissionDeniedError):
        gw.call("import_geometry", {"project": "other", "files": avl_files()})
    assert gw.call("airfoil_import", {"text": AIRFOIL.read_text()})["definition"]


def test_h1_replacement_slicing_raises_and_import_is_wired(svc, alice):
    """Replacement for verify_geometry_import_reference.py::test_h1 (strict xfail since #57):
    wing slicing still raises NotImplementedError; geometry import is now wired, exactly once,
    into the service, the HTTP API and the agent tools."""
    from aeroforge.io.reference import slice_wing_sections
    from aeroforge.service.tools import tool_catalog

    with pytest.raises(NotImplementedError):
        slice_wing_sections(None, [0.1, 0.2])
    app = create_app(svc, session=alice)
    routes = [(r.path, sorted(r.methods)) for r in app.routes if "import" in r.path]
    assert sorted(routes) == [("/api/airfoils/import", ["POST"]),
                              ("/api/projects/{project}/imports", ["POST"])]
    tiers = {t.name: t.tier for t in tool_catalog() if "import" in t.name}
    assert tiers == {"airfoil_import": "read", "import_geometry": "propose",
                     "import_file": "agent"}
