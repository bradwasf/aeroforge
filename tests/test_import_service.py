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
from typing import Any

import anyio
import pytest
import service_toy_plugins as TP
from api_client import api_client
from mcp import Client

from aeroforge.ai.config import Limits as AiLimits
from aeroforge.ai.session import AgentSession, InvalidAgentConfigError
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
    # the service uses the importers' own limits (aeroforge.io.Limits, with the user's import
    # settings applied: AeroForgeService.import_limits); a 12-triangle box against
    # max_triangles=5 must be refused as limit_exceeded (413), not stored
    monkeypatch.setattr(svc, "import_limits", lambda: Limits(max_triangles=5))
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
    # the service passes its import limits (the user's settings) to the importer
    monkeypatch.setattr(svc, "import_limits", lambda: Limits(cad_timeout_s=0.05))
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
    # as in production, a gateway's import roots are the ones approved in Settings (or
    # narrower): the service checks every agent import against the Settings roots too
    if perms.get("import_roots"):
        svc.apply_settings({"agent.import_roots": perms["import_roots"]},
                           by=svc.local_session(), confirm_loosen=True)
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


def test_path_import_report_names_no_absolute_user_path(svc, empty, tmp_path, monkeypatch):
    """#91 (carried from round 1): the stored report of an import by path wrote the absolute
    path of the user's file (and of every file it referenced), user name included. The home
    directory is now written ``~`` (as the release scripts record local paths), in the
    provenance and in every text of the report; the stored copies are unchanged."""
    home = tmp_path / "users" / "jdoe"
    approved = home / "designs"
    approved.mkdir(parents=True)
    for n in ("trainer.avl", "trainer.mass", "af4415.dat"):
        (approved / n).write_bytes((AVL / n).read_bytes())
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    svc.apply_settings({"agent.import_roots": [str(approved)]}, by=svc.local_session(),
                       confirm_loosen=True)
    out = svc.import_geometry(empty, by=svc.agent("bot"), path=str(approved / "trainer.avl"),
                              allow_paths=True, path_roots=[approved])
    stored = (svc.projects_dir / empty / out["report_file"]).read_text()
    for text in (stored, json.dumps(out["report"])):
        assert str(home) not in text and "jdoe" not in text, text
    report = json.loads(stored)
    assert report["provenance"]["path"] == "~/designs/trainer.avl"
    assert {r["path"] for r in report["provenance"]["referenced_files"]} == {
        "~/designs/trainer.mass", "~/designs/af4415.dat"}
    assert report["source"].startswith("~/designs/")
    for rel, n in zip(out["stored_files"], ("trainer.avl", "trainer.mass", "af4415.dat"),
                      strict=True):
        assert (svc.projects_dir / empty / rel).read_bytes() == (AVL / n).read_bytes()


def test_redacted_provenance_paths_are_written_with_slashes_on_windows():
    """On Windows the home prefix became ``~/`` but the rest kept its ``\\``
    (``~/designs\\trainer.avl``); a provenance path is now ``/``-separated everywhere."""
    from aeroforge.io.project_import import _posix_rest

    assert _posix_rest("~/designs\\trainer.avl", "~", sep="\\") == "~/designs/trainer.avl"
    assert _posix_rest("~/designs/trainer.avl", "~", sep="\\") == "~/designs/trainer.avl"
    # outside the home directory: as read; on POSIX a backslash is part of a file name
    assert _posix_rest("D:\\elsewhere\\x.avl", "~", sep="\\") == "D:\\elsewhere\\x.avl"
    assert _posix_rest("~/designs/a\\b.avl", "~", sep="/") == "~/designs/a\\b.avl"


def test_geometry_imported_is_written_with_its_report_as_one_logged_step(svc, alice, empty,
                                                                        monkeypatch):
    """#91 (carried from round 1): the import report and the ``geometry_imported`` event are
    one write-ahead step (``Project.write_logged``: the report is staged and described in the
    log intent before the event is appended), not a file written before the commit and an
    event appended afterwards with ``log_event``."""
    from aeroforge.project.store import Project

    seen: list[tuple[list[str], str, dict[str, Any]]] = []
    real = Project.write_logged

    def spy(self, files, event, **data):
        seen.append(([Path(f).relative_to(self.root).as_posix() for f in files], event, data))
        return real(self, files, event, **data)

    def no_log_event(self, event, **data):
        raise AssertionError(f"{event} logged without its effect")

    monkeypatch.setattr(Project, "write_logged", spy)
    monkeypatch.setattr(Project, "log_event", no_log_event)
    out = svc.import_geometry(empty, by=alice, files=avl_files())
    assert [(f, e) for f, e, _ in seen] == [([out["report_file"]], "geometry_imported")]
    assert seen[0][2]["revision"] == out["revision"]["id"] and seen[0][2]["report"] == (
        out["report_file"])
    root = svc.projects_dir / empty
    assert (root / out["report_file"]).is_file()
    Project.open(root).verify_log()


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
    # --import-root is tighten-only: it may narrow the folders approved in Settings, never add
    # one (it lives in the MCP client's configuration, which an agent may be able to write)
    home = tmp_path / "home"
    home.mkdir()
    approved = tmp_path / "approved"
    (approved / "sub").mkdir(parents=True)
    (home / "config.json").write_text(json.dumps({"agent": {"import_roots": [str(approved)]}}))
    try:
        srv.main(["--home", str(home), "--import-root", str(approved / "sub"),
                  "--import-root", str(tmp_path)])
    finally:
        for h, filters in before:
            h.filters[:] = filters
    assert seen["gw"].permissions.import_roots == [str(approved / "sub")]


def test_assistant_sessions_take_import_roots_from_config(svc, tmp_path):
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"import_roots": [str(tmp_path)]}}))
    s = AgentSession(svc, provider="custom", mode="propose", limits=AiLimits())
    assert s.gateway.permissions.import_roots == [str(tmp_path)]
    (svc.home / "config.json").write_text(json.dumps({"agent": {"import_roots": ["relative"]}}))
    with pytest.raises(InvalidAgentConfigError):  # an invalid policy fails closed (PR #109)
        AgentSession(svc, provider="custom", mode="propose", limits=AiLimits())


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


# =========================================================================================
# review fixes (PR #73, independent review): B1 data loss, B3 staging path, B4 memory,
# hard links, referenced files, message length
# =========================================================================================
REF = D / "reference"


def _stored_reference_files(svc, pid, rid) -> list[Path]:
    proj = svc.projects_dir / pid
    doc = json.loads((proj / "revisions" / f"{rid}.json").read_text())
    refs = doc["model"]["geometry"]["reference_geometry"]
    return [proj / r["file"] for r in refs.values()]


def test_b1_head_move_failure_keeps_the_landed_revisions_files(svc, alice, empty, monkeypatch):
    """B1: the head moves after the revision has landed; a failure there (ENOSPC) must not
    remove the stored copies the draft revision points at."""
    import errno

    from aeroforge.project.store import Project

    def full_disk(self, rev_id, *, expected):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Project, "_set_head", full_disk)
    files = [{"name": "box.stl", "content_base64": b64((REF / "box_mm_binary.stl").read_bytes())}]
    with pytest.raises(OSError):
        svc.import_geometry(empty, by=alice, files=files, options={"units": "mm"})
    monkeypatch.undo()
    revs = svc.list_revisions(empty)
    assert len(revs) == 1 and revs[0]["status"] == "draft" and svc.head_of(empty) is None
    stored = _stored_reference_files(svc, empty, revs[0]["id"])
    assert stored and all(p.is_file() for p in stored), stored


def test_b1_interrupt_after_the_commit_keeps_the_files(svc, alice, empty, monkeypatch):
    """B1: anything raised once the revision file is on disk (here a KeyboardInterrupt right
    after the commit returns) leaves the stored files in place."""
    from aeroforge.project.store import Project

    real = Project.commit

    def commit_then_interrupt(self, *a, **kw):
        real(self, *a, **kw)
        raise KeyboardInterrupt

    monkeypatch.setattr(Project, "commit", commit_then_interrupt)
    files = [{"name": "box.stl", "content_base64": b64((REF / "box_mm_binary.stl").read_bytes())}]
    with pytest.raises(KeyboardInterrupt):
        svc.import_geometry(empty, by=alice, files=files, options={"units": "mm"})
    monkeypatch.undo()
    revs = svc.list_revisions(empty)
    assert len(revs) == 1
    assert all(p.is_file() for p in _stored_reference_files(svc, empty, revs[0]["id"]))


def test_b1_refused_commit_still_cleans_up(svc, alice, empty, monkeypatch):
    """B1 counterpart: a commit refused before its revision file lands still removes the
    files the import created."""
    from aeroforge.project.store import Project

    def refuse(self, *a, **kw):
        raise OSError("refused before landing")

    monkeypatch.setattr(Project, "commit", refuse)
    files = [{"name": "box.stl", "content_base64": b64((REF / "box_mm_binary.stl").read_bytes())}]
    with pytest.raises(OSError):
        svc.import_geometry(empty, by=alice, files=files, options={"units": "mm"})
    assert not (svc.projects_dir / empty / "imports").exists()


def test_b1_unlistable_revisions_folder_keeps_the_files(svc, alice, empty, monkeypatch):
    """PR #73 re-review: if ``revisions/`` cannot be listed after a failed commit (EMFILE),
    it is unknown whether a revision landed, so the stored files are kept (before the fix
    the listing error read as "nothing landed" and they were removed)."""
    from aeroforge.io import project_import
    from aeroforge.project.store import Project

    real = project_import._revision_files
    calls: list[int] = []

    def listing(root):
        calls.append(1)
        return real(root) if len(calls) == 1 else None  # the check after the failure fails

    def refuse(self, *a, **kw):
        raise OSError("commit failed")

    monkeypatch.setattr(project_import, "_revision_files", listing)
    monkeypatch.setattr(Project, "commit", refuse)
    files = [{"name": "box.stl", "content_base64": b64((REF / "box_mm_binary.stl").read_bytes())}]
    with pytest.raises(OSError):
        svc.import_geometry(empty, by=alice, files=files, options={"units": "mm"})
    assert len(calls) == 2
    stored = [p for p in (svc.projects_dir / empty / "imports").rglob("*") if p.is_file()]
    assert stored


def _escaping_avl(ref: str) -> list[dict[str, str]]:
    avl = (AVL / "trainer.avl").read_text().replace("af4415.dat", ref)
    return [{"name": "trainer.avl", "text": avl},
            {"name": "trainer.mass", "content_base64": b64((AVL / "trainer.mass").read_bytes())}]


def _escaping_gltf(uri: str) -> list[dict[str, str]]:
    doc = json.loads((REF / "box.gltf").read_text())
    doc["buffers"][0]["uri"] = uri
    return [{"name": "box.gltf", "text": json.dumps(doc)},
            {"name": "box.bin", "content_base64": b64((REF / "box.bin").read_bytes())}]


@pytest.mark.parametrize(("files", "relative"), [
    (_escaping_avl("../outside.dat"), True), (_escaping_avl("/etc/hosts"), False),
    (_escaping_gltf("../box.bin"), True), (_escaping_gltf("/etc/hosts"), False)],
    ids=["avl-relative", "avl-absolute", "gltf-relative", "gltf-absolute"])
def test_b3_upload_errors_name_no_staging_path_and_no_option(client, svc, alice, empty,
                                                             private_tmp, files, relative):
    """B3: an upload whose references escape gets unsafe_input naming '<upload>', never the
    server's staging directory, and no hint at allow_outside_paths (not offered here)."""
    with pytest.raises(UnsafeImportError) as ei:
        svc.import_geometry(empty, by=alice, files=files, options={"units": "m"})
    r = client.post(f"/api/projects/{empty}/imports", json={"files": files, "units": "m"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsafe_input", r.text
    for msg in (ei.value.message, r.json()["error"]["message"]):
        assert str(private_tmp) not in msg and "aeroforge-upload-" not in msg, msg
        assert str(private_tmp.resolve()) not in msg, msg
        assert "allow_outside_paths" not in msg, msg
    if relative:  # the message names the import directory: as <upload>
        assert "<upload>" in ei.value.message, ei.value.message


def test_b3_public_import_message():
    from aeroforge.service.importing import public_import_message

    staging = Path(tempfile.gettempdir()) / "aeroforge-upload-x"
    msg = (f"file reference '../a' resolves outside the import directory {staging}; pass "
           "allow_outside_paths=True to permit it")
    assert public_import_message(msg, staging) == (
        "file reference '../a' resolves outside the import directory <upload>")
    msg = ("file reference '/a' is an absolute path; only files inside the import directory "
           "are read unless allow_outside_paths=True")
    assert public_import_message(msg, None) == (
        "file reference '/a' is an absolute path; only files inside the import directory are read")
    assert public_import_message(f"cannot read {staging}/a.dat: x", staging) == (
        "cannot read <upload>/a.dat: x")
    assert "allow_outside_paths" not in public_import_message(
        "x; set allow_outside_paths=True for that", None)


def test_public_import_message_windows_paths_with_forward_slashes():
    """#91 nit: an importer may print a Windows staging path with forward slashes
    (``Path.as_posix``); it is redacted like the backslash spelling."""
    from pathlib import PureWindowsPath

    from aeroforge.service.importing import public_import_message

    staging = PureWindowsPath(r"C:\Users\x\AppData\Local\Temp\aeroforge-upload-ab12")
    for spelt in (str(staging), staging.as_posix()):
        for sep in ("/", "\\"):
            msg = f"cannot read {spelt}{sep}a.dat: no such file"
            assert public_import_message(msg, staging) == "cannot read <upload>/a.dat: no such file"
        assert public_import_message(f"in {spelt}", staging) == "in <upload>"


@pytest.mark.parametrize("ref", ["C:/x.bin", "c:/dir/x.bin", "C:\\x.bin"])
def test_a_drive_letter_is_not_a_url(area, tmp_path, ref):
    """#91 nit: ``C:/x.bin`` was reported as "is a URL" (the URL pattern took the drive letter
    for a scheme). A reference with a drive is an absolute path on every OS; an agent path
    with one is not refused as a URL either. Real URLs still are."""
    from aeroforge.io.safety import UnsafeInputError, resolve_reference
    from aeroforge.service.importing import public_import_message

    with pytest.raises(UnsafeInputError) as ei:
        resolve_reference(tmp_path, ref)
    assert "absolute path" in str(ei.value) and "URL" not in str(ei.value)
    assert "URL" not in public_import_message(str(ei.value), None)
    try:
        resolve_import_path(ref, [area[0]])
    except (PathNotAllowedError, NotFoundError) as e:
        assert "URL" not in e.message, e.message
    for url in ("http://example.com/a.dat", "s3://bucket/a", "file:/etc/hosts", "ab:/x"):
        with pytest.raises(UnsafeInputError, match="URL"):
            resolve_reference(tmp_path, url)
        with pytest.raises(PathNotAllowedError, match="URL"):
            resolve_import_path(url, [area[0]])


def test_b4_read_limited_does_not_reserve_the_limit(tmp_path):
    """B4: read_limited read ``limit + 1`` bytes, which allocates the whole limit (1 GiB for
    binary formats) for every file, small or not."""
    import tracemalloc

    from aeroforge.io.safety import LimitExceededError, read_limited

    f = tmp_path / "small.bin"
    f.write_bytes(b"x" * 100_000)
    tracemalloc.start()
    try:
        assert read_limited(f, 1024**3) == b"x" * 100_000
        _cur, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2_000_000, peak
    with pytest.raises(LimitExceededError):
        read_limited(f, 99_999)
    assert read_limited(f, 100_000) == b"x" * 100_000


def test_b4_base64_is_decoded_without_a_copy_of_the_text(private_tmp):
    """B4: base64.b64decode(str) first makes an ASCII bytes copy of the whole text; the upload
    decoder reads the str in place (peak: the decoded bytes, not text + bytes)."""
    import tracemalloc

    from aeroforge.service.importing import UploadedFile, _decode

    raw = os.urandom(6 * 1024 * 1024)
    f = UploadedFile(name="a.bin", content_base64=b64(raw))
    tracemalloc.start()
    try:
        data = _decode(f, len(raw))
        _cur, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert data == raw
    assert peak < 1.2 * len(raw), (peak, len(raw))
    for bad in ("abc$", "YQ", "YQ==YQ=="):
        with pytest.raises(InvalidRequestError, match="invalid base64"):
            _decode(UploadedFile(name="a", content_base64=bad), 100)


def test_staging_releases_the_upload_text_and_bytes_before_the_import(private_tmp):
    """#91 memory: while the import runs (inside ``staged_uploads``), neither the request's
    base64 text nor the decoded bytes are still held: the text is dropped from the model as
    soon as it is decoded and each file's bytes once written (before the fix a successful
    64 MiB import held the 85 MiB text, and the loop variable kept the last file's bytes)."""
    import tracemalloc

    from aeroforge.service.importing import UploadedFile, staged_uploads

    raw = os.urandom(8 * 1024 * 1024)
    # the large file last: the last one written is the one a loop variable would keep
    files = [UploadedFile(name="a.txt", text="small"),
             UploadedFile(name="b.bin", content_base64=b64(raw))]
    tracemalloc.start()
    try:
        with staged_uploads(files, max_bytes=len(raw) + 100) as src:
            held, _peak = tracemalloc.get_traced_memory()
            assert all(f.content_base64 is None and f.text is None for f in files)
            assert src.read_text() == "small" and (src.parent / "b.bin").read_bytes() == raw
    finally:
        tracemalloc.stop()
    # 0.1x the file: allocations of the staging itself are a few KiB; a held copy is 1x
    assert held < 0.1 * len(raw), (held, len(raw))
    assert leftovers(private_tmp) == []


async def _asgi_call(app, path: str, body: bytes, *, declared: bool = True,
                     chunk: int = 65536, content_length: int | None = None,
                     extra_headers: tuple[tuple[bytes, bytes], ...] = (),
                     ) -> tuple[int, dict[str, str], bytes]:
    headers = [(b"host", b"127.0.0.1:47610"), (b"authorization", b"Bearer tok"),
               (b"content-type", b"application/json"), *extra_headers]
    if declared:
        n = len(body) if content_length is None else content_length
        headers.append((b"content-length", str(n).encode()))
    scope = {"type": "http", "method": "POST", "path": path, "headers": headers,
             "query_string": b"", "http_version": "1.1"}
    parts = [body[i:i + chunk] for i in range(0, len(body), chunk)] or [b""]
    msgs = [{"type": "http.request", "body": p, "more_body": i < len(parts) - 1}
            for i, p in enumerate(parts)]

    async def receive():
        if msgs:
            return msgs.pop(0)
        await anyio.sleep_forever()

    out: dict[str, Any] = {"body": b""}

    async def send(m):
        if m["type"] == "http.response.start":
            out["status"] = m["status"]
            out["headers"] = {k.decode(): v.decode() for k, v in m["headers"]}
        elif m["type"] == "http.response.body":
            out["body"] += m.get("body", b"")

    await app(scope, receive, send)
    return out["status"], out["headers"], out["body"]


def _guard(app, **kw):
    from aeroforge.server.security import LocalApiGuard

    return LocalApiGuard(app, token="tok", hosts=["127.0.0.1:47610"], origins=[],
                         max_body_bytes=1000, body_limits=[("/big", 1_000_000)], **kw)


def test_b4_large_bodies_are_served_one_at_a_time():
    """B4: a second large upload waits for the slot (then is served), or gets 503 with
    Retry-After when the wait runs out; small bodies on the same route never wait."""
    seen: list[tuple[str, type, int]] = []
    gate = anyio.Event()

    async def app(scope, receive, send):
        msg = await receive()
        seen.append((scope["path"], type(msg["body"]), len(msg["body"])))
        if len(msg["body"]) > 1000:
            await gate.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    big = json.dumps({"x": "y" * 200_000}).encode()
    small = b'{"x": 1}'

    async def main():
        results: dict[str, tuple] = {}
        g = _guard(app, large_body_wait_s=0.2)
        async with anyio.create_task_group() as tg:
            async def first():
                results["first"] = await _asgi_call(g, "/big", big)
            tg.start_soon(first)
            await anyio.sleep(0.05)
            results["refused"] = await _asgi_call(g, "/big", big)  # wait runs out
            results["chunked"] = await _asgi_call(g, "/big", big, declared=False)
            results["small"] = await _asgi_call(g, "/big", small)  # never waits
            gate.set()
        results["after"] = await _asgi_call(g, "/big", big)
        # with a longer wait, the second one is served once the first is done
        g2 = _guard(app, large_body_wait_s=5)
        gate2 = anyio.Event()

        async def app2(scope, receive, send):
            msg = await receive()
            if not results.get("released"):
                results["released"] = True
                await gate2.wait()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": msg["body"][:2]})
        g2.app = app2
        async with anyio.create_task_group() as tg:
            async def one(k):
                results[k] = await _asgi_call(g2, "/big", big)
            tg.start_soon(one, "w1")
            await anyio.sleep(0.05)
            tg.start_soon(one, "w2")
            await anyio.sleep(0.2)
            assert "w2" not in results  # waiting for the slot
            gate2.set()
        return results

    r = anyio.run(main)
    assert r["first"][0] == 200 and r["after"][0] == 200 and r["small"][0] == 200
    for k in ("refused", "chunked"):
        status, headers, body = r[k]
        assert status == 503 and json.loads(body)["error"]["code"] == "unavailable", r[k]
        assert int(headers["retry-after"]) >= 1
    assert r["w1"][0] == 200 and r["w2"][0] == 200
    # the large body reaches the app whole, as bytes
    assert ("/big", bytes, len(big)) in seen


def test_a_stalled_large_upload_times_out_and_releases_the_slot():
    """Issue #91: a slotted request that sends part of its body and stalls is answered 408
    (Connection: close) once ``large_body_read_s`` has passed, and the slot is released: the
    next large upload, waiting for the slot, is served. Before, the stalled request held the
    slot for ever and the waiting one got 503."""
    import time

    async def app(scope, receive, send):
        msg = await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": str(len(msg["body"])).encode()})

    big = json.dumps({"x": "y" * 200_000}).encode()

    async def stalled(g):
        headers = [(b"host", b"127.0.0.1:47610"), (b"authorization", b"Bearer tok"),
                   (b"content-type", b"application/json"),
                   (b"content-length", str(len(big)).encode())]
        scope = {"type": "http", "method": "POST", "path": "/big", "headers": headers,
                 "query_string": b"", "http_version": "1.1"}
        msgs = [{"type": "http.request", "body": big[:5000], "more_body": True}]
        out: dict[str, Any] = {"body": b""}

        async def receive():
            if msgs:
                return msgs.pop(0)
            await anyio.sleep_forever()  # the client never sends the rest

        async def send(m):
            if m["type"] == "http.response.start":
                out["status"] = m["status"]
                out["headers"] = {k.decode(): v.decode() for k, v in m["headers"]}
            else:
                out["body"] += m.get("body", b"")

        await g(scope, receive, send)
        return out

    async def main():
        res: dict[str, Any] = {}
        g = _guard(app, large_body_wait_s=5, large_body_read_s=0.5)
        t0 = time.monotonic()
        async with anyio.create_task_group() as tg:
            async def first():
                res["stalled"] = await stalled(g)
                res["t_stalled"] = time.monotonic() - t0
            tg.start_soon(first)
            await anyio.sleep(0.05)
            res["next"] = await _asgi_call(g, "/big", big)  # waits for the slot
        # a slow trickle cannot extend the total deadline
        trickle = [{"type": "http.request", "body": big[i:i + 10_000], "more_body": True}
                   for i in range(0, 50_000, 10_000)]

        async def slow_receive():
            await anyio.sleep(0.2)
            return trickle.pop(0) if trickle else {"type": "http.request", "body": b"",
                                                    "more_body": True}
        out: dict[str, Any] = {}

        async def send(m):
            out.setdefault("status", m.get("status"))
        scope = {"type": "http", "method": "POST", "path": "/big", "query_string": b"",
                 "headers": [(b"host", b"127.0.0.1:47610"), (b"authorization", b"Bearer tok"),
                             (b"content-type", b"application/json")]}  # no length: slotted
        with anyio.fail_after(10):
            await _guard(app, large_body_read_s=0.5)(scope, slow_receive, send)
        res["trickle"] = out["status"]
        return res

    r = anyio.run(main)
    st = r["stalled"]
    assert st["status"] == 408 and json.loads(st["body"])["error"]["code"] == "request_timeout"
    assert st["headers"]["connection"] == "close"
    assert 0.4 < r["t_stalled"] < 5
    assert r["next"][0] == 200 and r["next"][2] == str(len(big)).encode()
    assert r["trickle"] == 408
    for bad in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            _guard(app, large_body_read_s=bad)


def _paced_call(g, body: bytes, *, declared: bool, chunk: int, every_s: float,
                stall_after: int | None = None):
    """POST ``body`` to ``/big`` in ``chunk``-byte pieces, one every ``every_s`` seconds;
    with ``stall_after``, the client stops sending after that many pieces."""
    headers = [(b"host", b"127.0.0.1:47610"), (b"authorization", b"Bearer tok"),
               (b"content-type", b"application/json")]
    if declared:
        headers.append((b"content-length", str(len(body)).encode()))
    scope = {"type": "http", "method": "POST", "path": "/big", "headers": headers,
             "query_string": b"", "http_version": "1.1"}
    parts = [body[i:i + chunk] for i in range(0, len(body), chunk)]
    sent = [0]
    out: dict[str, Any] = {"body": b""}

    async def receive():
        i = sent[0]
        if (stall_after is not None and i >= stall_after) or i >= len(parts):
            await anyio.sleep_forever()
        if i:
            await anyio.sleep(every_s)
        sent[0] += 1
        return {"type": "http.request", "body": parts[i], "more_body": i < len(parts) - 1}

    async def send(m):
        if m["type"] == "http.response.start":
            out["status"] = m["status"]
        else:
            out["body"] += m.get("body", b"")

    return g(scope, receive, send), out


def test_issue_101_the_upload_deadline_scales_with_the_declared_length():
    """Issue #101: the slotted body-read deadline was a flat total (60 s), whatever the
    size, so a 64 MiB upload needed at least 1.1 MB/s. It is now the floor
    (``large_body_read_s``) plus the declared length at the minimum rate
    (``large_body_min_rate``); a body without a declared length gets the floor plus what it
    has delivered so far at that rate. Scaled down here: floor 0.3 s, 100 000 B/s."""
    import time

    async def app(scope, receive, send):
        msg = await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": str(len(msg["body"])).encode()})

    body = json.dumps({"x": "y" * 199_991}).encode()  # 200 000 bytes: deadline 0.3 + 2.0 s
    assert len(body) == 200_000

    def guard():
        return _guard(app, large_body_read_s=0.3, large_body_min_rate=100_000)

    async def main():
        res: dict[str, Any] = {}
        # 1.35 s at about 150 000 B/s: past the floor, within floor + length / rate
        call, out = _paced_call(guard(), body, declared=True, chunk=20_000, every_s=0.15)
        await call
        res["paced"] = out
        # the same body, stalled after half: refused once floor + length / rate has passed
        t0 = time.monotonic()
        call, out = _paced_call(guard(), body, declared=True, chunk=20_000, every_s=0.05,
                                stall_after=5)
        with anyio.fail_after(10):
            await call
        res["stalled"], res["t_stalled"] = out, time.monotonic() - t0
        # without a declared length: each delivered chunk extends the deadline by its size
        # at the minimum rate (20 000 B = 0.2 s, sent every 0.15 s), so a steady upload
        # is served; one that stops is refused at floor + received / rate (0.3 + 1.0 s)
        call, out = _paced_call(guard(), body, declared=False, chunk=20_000, every_s=0.15)
        await call
        res["chunked"] = out
        t0 = time.monotonic()
        call, out = _paced_call(guard(), body, declared=False, chunk=20_000, every_s=0.05,
                                stall_after=5)
        with anyio.fail_after(10):
            await call
        res["chunked_stalled"], res["t_chunked"] = out, time.monotonic() - t0
        return res

    r = anyio.run(main)
    assert r["paced"]["status"] == 200 and r["paced"]["body"] == b"200000", r["paced"]
    assert r["chunked"]["status"] == 200 and r["chunked"]["body"] == b"200000", r["chunked"]
    st = r["stalled"]
    assert st["status"] == 408
    msg = json.loads(st["body"])["error"]["message"]
    assert "2.3 s" in msg and "100000 bytes/s" in msg, msg
    assert 2.0 < r["t_stalled"] < 5
    assert r["chunked_stalled"]["status"] == 408
    assert 1.1 < r["t_chunked"] < 4
    for bad in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            _guard(app, large_body_min_rate=bad)
    from aeroforge.server.security import (
        DEFAULT_LARGE_BODY_MIN_RATE,
        DEFAULT_LARGE_BODY_READ_S,
        large_body_deadline_s,
    )

    # the defaults: a 64 MiB upload (85 MiB of base64 JSON, the import route's limit) has
    # floor + 85 MiB at 512 KiB/s = 30 + 170 s
    assert (DEFAULT_LARGE_BODY_READ_S, DEFAULT_LARGE_BODY_MIN_RATE) == (30.0, 512 * 1024)
    assert large_body_deadline_s(85 * 2**20) == pytest.approx(200.0)


def test_live_uvicorn_stalled_upload_gets_408_and_the_next_upload_is_served():
    """Issue #91 against real uvicorn (h11), on a port the OS picks: a client that sends
    headers and part of a large body and then stalls gets 408 and its connection is closed;
    a second large upload that waits for the slot is served. Also measures how long a
    64 MiB upload over loopback takes (the basis of the 60 s default)."""
    import socket
    import threading
    import time

    import uvicorn

    from aeroforge.server.security import DEFAULT_LARGE_BODY_READ_S, LocalApiGuard

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return
        msg = await receive()
        body = str(len(msg["body"])).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    guard = LocalApiGuard(app, token="tok", hosts=[host], origins=[], max_body_bytes=1000,
                          body_limits=[("/big", 80 * 2**20)], large_body_wait_s=8,
                          large_body_read_s=1.0)
    server = uvicorn.Server(uvicorn.Config(guard, log_level="warning", lifespan="off"))
    th = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started:
            assert time.monotonic() < deadline and th.is_alive(), "uvicorn did not start"
            time.sleep(0.02)

        def head(n: int) -> bytes:
            return (f"POST /big HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer tok\r\n"
                    f"Content-Type: application/json\r\nContent-Length: {n}\r\n\r\n").encode()

        def read_response(c: socket.socket) -> bytes:
            c.settimeout(15)
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    return data  # the server closed the connection
                data += chunk

        stalled = socket.create_connection(("127.0.0.1", port))
        stalled.sendall(head(200_000) + b"{" + b"x" * 999)
        time.sleep(0.1)
        t0 = time.monotonic()
        nxt = socket.create_connection(("127.0.0.1", port))
        body = b'"' + b"y" * 199_998 + b'"'
        nxt.sendall(head(len(body)) + body)
        stalled_resp = read_response(stalled)  # returns only once the server closes it
        nxt.shutdown(socket.SHUT_WR)
        nxt_resp = read_response(nxt)
        waited = time.monotonic() - t0
        stalled.close()
        nxt.close()
        assert stalled_resp.startswith(b"HTTP/1.1 408"), stalled_resp[:200]
        assert b"request_timeout" in stalled_resp
        assert nxt_resp.startswith(b"HTTP/1.1 200"), nxt_resp[:200]
        assert nxt_resp.endswith(str(len(body)).encode())
        assert waited < 8  # served after the stalled one's 1 s deadline, not refused

        # one 64 MiB upload over loopback, timed (the default deadline is 60 s)
        mib64 = b'"' + b"z" * (64 * 2**20 - 2) + b'"'
        c = socket.create_connection(("127.0.0.1", port))
        t1 = time.monotonic()
        c.sendall(head(len(mib64)) + mib64)
        c.shutdown(socket.SHUT_WR)
        resp = read_response(c)
        took = time.monotonic() - t1
        c.close()
        assert resp.startswith(b"HTTP/1.1 200") and resp.endswith(str(len(mib64)).encode())
        print(f"64 MiB loopback upload through the guard: {took:.3f} s")
        assert took < DEFAULT_LARGE_BODY_READ_S / 10
    finally:
        server.should_exit = True
        th.join(20)


def test_b4_guard_checks_the_declared_length():
    async def app(scope, receive, send):  # pragma: no cover - never reached
        raise AssertionError

    g = _guard(app)
    big = b"x" * 5000

    async def main():
        headers = [(b"host", b"127.0.0.1:47610"), (b"authorization", b"Bearer tok"),
                   (b"content-type", b"application/json"), (b"content-length", b"6000")]
        scope = {"type": "http", "method": "POST", "path": "/big", "headers": headers,
                 "query_string": b""}
        msgs = [{"type": "http.request", "body": big, "more_body": False}]
        out = {}

        async def receive():
            return msgs.pop(0)

        async def send(m):
            out.setdefault("status", m.get("status"))

        await g(scope, receive, send)
        return out["status"]

    assert anyio.run(main) == 400


def test_b4_http_import_body_errors_keep_their_shape(client, empty):
    """The import route parses its body itself (B4); errors stay FastAPI's 422."""
    url = f"/api/projects/{empty}/imports"
    r = client.post(url, content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["type"] == "json_invalid"
    assert r.json()["detail"][0]["loc"][0] == "body"
    r = client.post(url, content=b"", headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body"]
    r = client.post(url, json={"files": avl_files(), "frame": "z_up"})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "frame"]
    r = client.post(url, json=[1])
    assert r.status_code == 422


def test_b4_openapi_documents_the_import_body(client):
    doc = client.get("/openapi.json").json()
    body = doc["paths"]["/api/projects/{project}/imports"]["post"]["requestBody"]
    assert body["content"]["application/json"]["schema"]["$ref"].endswith("/GeometryImportRequest")
    schemas = doc["components"]["schemas"]
    assert "UploadedFile" in schemas and "files" in schemas["GeometryImportRequest"]["properties"]


def _hardlink_or_skip(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except (OSError, NotImplementedError) as e:  # pragma: no cover - FS without hard links
        pytest.skip(f"no hard links here: {e}")


def test_hard_link_to_the_token_file_is_refused(area, monkeypatch):
    root, _ = area
    state = root.parent / "state"
    (state / "server").mkdir(parents=True)
    tok = state / "server" / "api-token-47610"
    tok.write_text("tok")
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(state))
    _hardlink_or_skip(tok, root / "wing.dat")
    with pytest.raises(PathNotAllowedError, match="state or configuration") as ei:
        resolve_import_path("wing.dat", [root])
    assert str(state) not in ei.value.message


@pytest.mark.skipif(os.name != "posix", reason="POSIX symbolic links and inode identity")
def test_a_component_swapped_around_the_open_is_refused(area, monkeypatch):
    """#91 (carried from round 1), time of check and time of use: a folder inside the
    approved directory is a symbolic link that a same-user process points outside just while
    the importer opens the file and back inside before the read policy resolves the path. The
    outside file is never read (before the fix its content came back). Since the PR #143
    review the path is resolved before the open (and opened with O_NOFOLLOW) and the policy
    judges the descriptor's own path, so this swap no longer even changes which file is
    opened: the inside file is read, or the read is refused; never the outside content.
    ``tests/test_import_race.py`` swaps a component of the resolved path itself."""
    from aeroforge.io import safety
    from aeroforge.io.safety import UnsafeInputError, read_regular
    from aeroforge.service.importing import import_read_policy

    root, outside = area
    (root / "real").mkdir()
    (root / "real" / "secret.dat").write_text("inside")  # same name as the outside file
    link = root / "sub2"
    link.symlink_to(root / "real")
    real_open = os.open

    def swapping_open(path, flags, *a, **kw):
        if Path(path).name != "secret.dat":
            return real_open(path, flags, *a, **kw)
        link.unlink()
        link.symlink_to(outside)  # outside while it opens ...
        try:
            return real_open(path, flags, *a, **kw)
        finally:
            link.unlink()
            link.symlink_to(root / "real")  # ... back inside before it is checked

    monkeypatch.setattr(safety.os, "open", swapping_open)
    with safety.read_policy(import_read_policy([root])):
        try:
            got = read_regular(link / "secret.dat")
        except UnsafeInputError:
            got = None
    assert got in (None, b"inside")
    monkeypatch.undo()
    with safety.read_policy(import_read_policy([root])):  # without the swap it is read
        assert read_regular(link / "secret.dat") == b"inside"


def test_hard_linked_files_are_refused_for_path_imports(area):
    root, outside = area
    _hardlink_or_skip(outside / "secret.dat", root / "linked.dat")
    with pytest.raises(PathNotAllowedError, match="hard link"):
        resolve_import_path("linked.dat", [root])
    assert resolve_import_path("sub/wing.dat", [root]) == (root / "sub" / "wing.dat").resolve()


def _approved_trainer(root: Path, afile: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "trainer.avl").write_text((AVL / "trainer.avl").read_text().replace("af4415.dat", afile))
    (root / "trainer.mass").write_bytes((AVL / "trainer.mass").read_bytes())
    return root / "trainer.avl"


def test_referenced_files_follow_the_path_rules(svc, empty, tmp_path, monkeypatch):
    """Files a main file references (AFILE, .mass) obey the agent path rules: no hidden
    components, never the AeroForge home or the state directory, no hard links."""
    root = tmp_path / "approved"
    perms = {"import_roots": [str(tmp_path)]}
    # hidden folder under the approved root
    main = _approved_trainer(root, ".private/af4415.dat")
    (root / ".private").mkdir()
    (root / ".private" / "af4415.dat").write_bytes((AVL / "af4415.dat").read_bytes())
    err, out = call(svc, "import_geometry", {"project": empty, "path": str(main)}, **perms)
    assert err and out["error"]["code"] == "unsafe_input" and "hidden" in out["error"]["message"]
    # the AeroForge home (tmp_path/home, inside the approved root here): its config.json is
    # never read through a reference
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text('{"agent": {}}')
    main = _approved_trainer(tmp_path / "top", "af4415.dat")
    (tmp_path / "top" / "home").symlink_to(svc.home, target_is_directory=True)
    main = _approved_trainer(tmp_path / "top", "home/config.json")
    err, out = call(svc, "import_geometry", {"project": empty, "path": str(main)}, **perms)
    assert err and out["error"]["code"] == "unsafe_input", out
    assert "home" in out["error"]["message"] and str(svc.home) not in out["error"]["message"]
    # a hard-linked .mass next to the main file
    root2 = tmp_path / "approved2"
    main = _approved_trainer(root2, "af4415.dat")
    (root2 / "af4415.dat").write_bytes((AVL / "af4415.dat").read_bytes())
    (root2 / "trainer.mass").unlink()
    (tmp_path / "orig.mass").write_bytes((AVL / "trainer.mass").read_bytes())
    _hardlink_or_skip(tmp_path / "orig.mass", root2 / "trainer.mass")
    err, out = call(svc, "import_geometry", {"project": empty, "path": str(main)}, **perms)
    assert err and out["error"]["code"] == "unsafe_input" and "hard link" in out["error"]["message"]
    assert svc.list_revisions(empty) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFOs")
def test_importers_never_open_a_fifo(tmp_path):
    """A FIFO is refused at once, never waited on (it would block until a writer appears)."""
    import threading

    from aeroforge.io.safety import UnsafeInputError, read_limited

    os.mkfifo(tmp_path / "pipe.dat")
    out: dict[str, Any] = {}

    def run():
        try:
            read_limited(tmp_path / "pipe.dat", 1000)
        except Exception as e:
            out["e"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(10)
    if t.is_alive():  # unblock the reader so the test process can finish
        with open(tmp_path / "pipe.dat", "wb"):
            pass
        pytest.fail("read_limited blocked on a FIFO")
    assert isinstance(out.get("e"), UnsafeInputError), out


def test_import_message_length_is_capped(client, svc, alice, empty):
    from aeroforge.service.importing import MAX_IMPORT_MESSAGE_CHARS

    long = "m" * (MAX_IMPORT_MESSAGE_CHARS + 1)
    with pytest.raises(InvalidRequestError, match="limited"):
        svc.import_geometry(empty, by=alice, files=avl_files(), message=long)
    r = client.post(f"/api/projects/{empty}/imports", json={"files": avl_files(), "message": long})
    assert r.status_code == 422
    err, out = call(svc, "import_geometry", {"project": empty, "files": avl_files(),
                                             "message": long})
    assert err and out["error"]["code"] == "invalid_request"
    assert svc.list_revisions(empty) == []
    ok = "m" * MAX_IMPORT_MESSAGE_CHARS
    assert svc.import_geometry(empty, by=alice, files=avl_files(), message=ok)["revision"]


def test_propose_change_message_has_the_import_cap(client, svc, alice):
    """#91 "consider": ``propose_change`` takes the same 10 000-character message cap as
    the imports, on the service, the HTTP route and the agent tool (before, any length was
    stored in the revision and the log)."""
    from aeroforge.service.importing import MAX_IMPORT_MESSAGE_CHARS

    pid = svc.create_project("Toy", model=TP.model_dict(), template="toy-fixed-wing",
                             by=alice)["id"]
    edits = [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "83 kg"}]
    long = "m" * (MAX_IMPORT_MESSAGE_CHARS + 1)
    with pytest.raises(InvalidRequestError, match="limited") as ei:
        svc.propose_change(pid, edits, message=long, by=alice)
    assert ei.value.details == {"max_chars": MAX_IMPORT_MESSAGE_CHARS}
    r = client.post(f"/api/projects/{pid}/changes", json={"edits": edits, "message": long})
    assert r.status_code == 422, r.text
    err, out = call(svc, "propose_change", {"project": pid, "edits": edits, "message": long},
                    projects=[pid])
    assert err and out["error"]["code"] == "invalid_request", out
    assert len(svc.list_revisions(pid)) == 1  # nothing stored
    ok = "m" * MAX_IMPORT_MESSAGE_CHARS
    assert svc.propose_change(pid, edits, message=ok, by=alice)["revision"]["message"] == ok


def test_airfoil_import_tool_states_the_relative_path_base(svc):
    async def tools(c):
        return {t.name: t for t in (await c.list_tools()).tools}

    desc = mcp(svc, tools, tier="read")["airfoil_import"].description
    assert "relative to the project folder" in desc and "first approved import directory" in desc


def test_b4_content_length_with_transfer_encoding_is_refused():
    """PR #73 re-review: ``Content-Length: 5`` plus ``Transfer-Encoding: chunked`` read as a
    small body and skipped the large-upload slot, while the server read the whole chunked
    body. Both headers together are refused before any body is read."""
    reached: list[int] = []

    async def app(scope, receive, send):
        reached.append(1)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    big = json.dumps({"x": "y" * 200_000}).encode()
    status, _, body = anyio.run(lambda: _asgi_call(
        _guard(app), "/big", big, content_length=5,
        extra_headers=((b"transfer-encoding", b"chunked"),)))
    assert status == 400 and b"Transfer-Encoding" in body and reached == []


def test_b4_small_path_refuses_a_body_longer_than_its_content_length():
    reached: list[int] = []

    async def app(scope, receive, send):
        reached.append(1)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    status, _, body = anyio.run(lambda: _asgi_call(_guard(app), "/big", b'{"x": 12345}',
                                                   content_length=5, chunk=4))
    assert status == 400 and b"longer than Content-Length" in body and reached == []


# =========================================================================================
# issue #94 item 3: a missing on-demand component is typed and carries the install offer
# =========================================================================================
def _without_cad(monkeypatch):
    import aeroforge.geometry.cad as cad

    monkeypatch.setattr(cad, "cad_available", lambda: False)


def test_step_import_without_the_cad_component_offers_it(svc, alice, empty, monkeypatch, private_tmp):
    from aeroforge.optional import ComponentRequiredError
    from aeroforge.service.errors import ComponentRequiredServiceError

    _without_cad(monkeypatch)
    step = (D / "reference" / "box_mm.step").read_bytes()
    with pytest.raises(ComponentRequiredServiceError) as ei:
        svc.import_geometry(empty, by=alice, options={"units": "mm"},
                            files=[{"name": "box.step", "content_base64": b64(step)}])
    e = ei.value
    assert e.code == "component_required" and e.status == 422 and isinstance(e, ImportFailedError)
    want = ComponentRequiredError("cad", "STEP import").offer()
    assert e.details == want and e.details["install_command"] == "aeroforge components install cad"
    assert e.details["requires_user_action"] is True
    assert svc.list_revisions(empty) == [] and leftovers(private_tmp) == []


def test_http_step_import_without_the_cad_component_offers_it(client, empty, monkeypatch):
    _without_cad(monkeypatch)
    step = (D / "reference" / "box_mm.step").read_bytes()
    r = client.post(f"/api/projects/{empty}/imports",
                    json={"files": [{"name": "box.step", "content_base64": b64(step)}], "units": "mm"})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "component_required"
    assert err["details"]["component"] == "cad" and err["details"]["feature"] == "STEP import"
    assert err["details"]["install_command"] == "aeroforge components install cad"
