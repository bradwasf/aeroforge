"""Round-2 independent verification (T23, PR #38 at ec0a095): dependency closure, licence
acceptance, the D8 static-link declaration check and payload notices.

Throwaway keys and CA only. Strict xfails name the round-2 defect IDs (R2-…) of
``validation/reports/components-verification.md``.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from aeroforge.components.bundle import import_bundle
from aeroforge.components.cli import main as cli_main
from aeroforge.components.errors import (
    BlockedError,
    ComponentError,
    ExpiredIndexError,
    LicenceBlockedError,
    PlatformError,
    UsageError,
)
from components_helpers import OTHER_PLATFORM, HttpsServer, Publisher, ThrowawayCA

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
from build_solver import check_static_links  # noqa: E402


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _artifact_requests(srv: HttpsServer) -> list[str]:
    return [r["path"] for r in srv.requests if ".tar" in r["path"]]


def _chain(
    pub: Publisher, *, top: dict | None = None, mid: dict | None = None, low: dict | None = None
) -> None:
    """Three levels: app -> mid -> low (each a separate component)."""
    pub.add_solver("low", "1.0.0", banner="FAKESOLVER Version 1.0.0", **(low or {}))
    pub.add_solver(
        "mid",
        "2.0.0",
        banner="FAKESOLVER Version 2.0.0",
        dependencies=[{"id": "low", "versions": ">=1.0.0,<2.0.0"}],
        **(mid or {}),
    )
    pub.add_solver(
        "app",
        "3.0.0",
        banner="FAKESOLVER Version 3.0.0",
        dependencies=[{"id": "mid", "versions": ">=2.0.0,<3.0.0"}],
        **(top or {}),
    )


# ---------------------------------------------------------------------------------------
# nothing is downloaded before the whole closure is checked (VC-09)
# ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "where,why",
    [
        ("low", "licence"),
        ("low", "platform"),
        ("low", "revoked"),
        ("mid", "licence"),
        ("top", "licence"),
        ("top", "platform"),
        ("top", "revoked"),
    ],
)
def test_a_refusal_anywhere_in_a_three_level_closure_downloads_nothing(
    tmp_path: Path, ca: ThrowawayCA, where: str, why: str
) -> None:
    pub = Publisher(tmp_path)
    bad: dict = {
        "licence": {"licence": {"verdict": "needs-review", "reasons": ["t"]}},
        "platform": {"platforms": [OTHER_PLATFORM]},
        "revoked": {},
    }[why]
    _chain(pub, **{where: bad})
    name = {"low": "low", "mid": "mid", "top": "app"}[where]
    ver = {"low": "1.0.0", "mid": "2.0.0", "app": "3.0.0"}[name]
    revoked = (
        [{"id": name, "version": ver, "revision": 1, "reason": "test"}]
        if why == "revoked"
        else None
    )
    pub.publish(1, revoked=revoked)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises((LicenceBlockedError, PlatformError, BlockedError)):
            m.install("app", accept_licence=True, display=lambda *_: None)
        assert _artifact_requests(srv) == []
    assert m.installed() == []


def test_expired_index_and_total_disk_are_checked_for_the_closure_first(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    from unittest import mock

    import aeroforge.components.manager as mgr

    pub = Publisher(tmp_path)
    _chain(pub)
    pub.publish(1)
    clock = {"t": dt.datetime.now(dt.UTC)}
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca, now=lambda: clock["t"])
        m.refresh()
        sizes = [a["size"] + a["installed_size"] for x in pub.manifests for a in x["artifacts"]]
        # enough for any single component, not for the three together
        free = max(sizes) + mgr._DISK_MARGIN + 1

        class DU:
            def __init__(self, free: int) -> None:
                self.free = free

        with mock.patch.object(mgr.shutil, "disk_usage", lambda p: DU(free)):
            with pytest.raises(ComponentError, match="and its dependencies"):
                m.install("app")
        clock["t"] += dt.timedelta(days=400)
        with pytest.raises(ExpiredIndexError):
            m.install("app")
        assert _artifact_requests(srv) == [] and m.installed() == []


# ---------------------------------------------------------------------------------------
# acceptance is per component and only for displayed terms (VC-11)
# ---------------------------------------------------------------------------------------
def _terms_pub(pub: Publisher) -> None:
    _chain(
        pub,
        low={"licence": {"requires_acceptance": True, "terms": "LOW TERMS"}},
        top={"licence": {"requires_acceptance": True, "terms": "APP TERMS"}},
    )


def test_acceptance_mapping_must_cover_each_component_with_the_exact_terms(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = Publisher(tmp_path)
    _terms_pub(pub)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError) as e:
            m.install("app")
        shas = {a["id"]: a["terms_sha256"] for a in e.value.acceptances}  # type: ignore[attr-defined]
        assert set(shas) == {"low", "app"}
        for partial in (
            {"app": shas["app"]},
            {"low": shas["low"]},
            {"app": shas["app"], "low": "0" * 64},
            {"app": shas["low"], "low": shas["low"]},
        ):
            with pytest.raises(LicenceBlockedError):
                m.install("app", accept_licence=partial)
            assert m.installed() == [] and _artifact_requests(srv) == []
        with pytest.raises(UsageError, match="display"):
            m.install("app", accept_licence=True)  # no display callback: refused
        assert _artifact_requests(srv) == []
        m.install("app", accept_licence=shas)
    acc = {
        p.parent.name: json.loads(p.read_text())
        for p in (tmp_path / "s" / "acceptances").rglob("*.json")
    }
    assert set(acc) == {"low", "app"}
    assert {a["displayed"] for a in acc.values()} == {"caller-displayed"}


def test_cli_prints_every_components_terms_before_recording_it(
    tmp_path: Path, ca: ThrowawayCA, capsys: pytest.CaptureFixture[str]
) -> None:
    from unittest import mock

    pub = Publisher(tmp_path)
    _terms_pub(pub)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with mock.patch("aeroforge.components.cli._mgr", return_value=m):
            rc = cli_main(["install", "app"])
            first = capsys.readouterr()
            assert (
                rc != 0
                and "LOW TERMS" in first.err + first.out
                and "APP TERMS" in first.err + first.out
            )
            assert m.installed() == []
            rc = cli_main(["install", "app", "--accept-licence"])
        out = capsys.readouterr()
    assert rc == 0
    text = out.err + out.out
    assert text.index("LOW TERMS") < text.index("APP TERMS")


# ---------------------------------------------------------------------------------------
# bundle import honours the closure (VC-10), including the round-1 weak guard
# ---------------------------------------------------------------------------------------
def _hand_bundle(pub: Publisher, path: Path, skip: tuple[str, ...] = ()) -> Path:
    with tarfile.open(path, "w") as tf:
        for f in sorted(pub.out.iterdir()):
            if any(f.name.startswith(s) for s in skip):
                continue
            tf.add(f, arcname=f.name if f.name.startswith("index.json") else f"artifacts/{f.name}")
    return path


@pytest.mark.parametrize("case", ["low blocked", "low missing", "mid platform"])
def test_bundle_import_never_installs_a_dependant_without_its_closure(
    tmp_path: Path, case: str
) -> None:
    pub = Publisher(tmp_path)
    if case == "low blocked":
        _chain(pub, low={"licence": {"verdict": "needs-review", "reasons": ["t"]}})
    elif case == "mid platform":
        _chain(pub, mid={"platforms": [OTHER_PLATFORM]})
    else:
        _chain(pub)
    pub.publish(1)
    b = _hand_bundle(pub, tmp_path / "b.tar", skip=("low-",) if case == "low missing" else ())
    m = pub.manager(tmp_path / "air")
    rep = import_bundle(m, b, accept_licence=True, display=lambda *_: None)
    got = {r["id"] for r in m.installed()}
    assert "app" not in got and "mid" not in got, (got, rep)
    if case == "mid platform":
        assert got == {"low"}  # an independent, acceptable member is still installed


# ---------------------------------------------------------------------------------------
# D8: undeclared static libraries must fail the build (ccwrap + check_static_links)
# ---------------------------------------------------------------------------------------
def _cc() -> str | None:
    return shutil.which("cc")


def _ccwrap_link(tmp_path: Path, link_args: list[str]) -> tuple[Path, str]:
    """Build libfoo.a, link main through ccwrap with ``link_args``; return (arglog, nm output)."""
    cc = _cc()
    assert cc
    (tmp_path / "foo.c").write_text("int aeroforge_r2_foo(void){return 42;}\n")
    (tmp_path / "main.c").write_text(
        "int aeroforge_r2_foo(void);\nint main(void){return aeroforge_r2_foo()==42?0:1;}\n"
    )
    subprocess.run([cc, "-c", "foo.c", "-o", "foo.o"], cwd=tmp_path, check=True)
    subprocess.run(["ar", "rcs", "libfoo.a", "foo.o"], cwd=tmp_path, check=True)
    log = tmp_path / "arglog.txt"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log)}
    wrap = str(ROOT / "scripts" / "components" / "ccwrap")
    subprocess.run(
        ["sh", wrap, cc, "-c", "main.c", "-o", "main.o"], cwd=tmp_path, env=env, check=True
    )
    subprocess.run(
        ["sh", wrap, cc, "-o", "main", "main.o", *link_args], cwd=tmp_path, env=env, check=True
    )
    assert subprocess.run([str(tmp_path / "main")]).returncode == 0
    nm = subprocess.run(
        ["nm", str(tmp_path / "main")], capture_output=True, text=True, check=True
    ).stdout
    return log, nm


@pytest.mark.skipif(_cc() is None, reason="needs a C compiler")
def test_static_archive_by_path_is_refused_unless_declared(tmp_path: Path) -> None:
    log, nm = _ccwrap_link(tmp_path, ["libfoo.a"])
    assert re.search(r" T _?aeroforge_r2_foo", nm)  # really linked statically
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [])
    assert check_static_links(log, [{"name": "foo", "archive": r"libfoo\.a$"}])["used"] == ["foo"]


@pytest.mark.xfail(
    strict=True,
    reason="R2-L2: check_static_links recognises only -static* / "
    "-Bstatic flags and '*.a' arguments; '-L. -lfoo' resolving to libfoo.a (no "
    "shared library in the search path) links the archive statically and passes "
    "undeclared",
)
@pytest.mark.skipif(_cc() is None, reason="needs a C compiler")
def test_static_archive_found_through_dash_l_is_refused_unless_declared(tmp_path: Path) -> None:
    log, nm = _ccwrap_link(tmp_path, ["-L.", "-lfoo"])
    assert re.search(r" T _?aeroforge_r2_foo", nm)  # libfoo.a's code is in the binary
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [])


@pytest.mark.xfail(
    strict=True,
    reason="R2-L2: GNU ld's '-l:libfoo.a' (static archive by file "
    "name) starts with '-' and is not recognised as an archive",
)
def test_gnu_colon_archive_form_is_refused_unless_declared(tmp_path: Path) -> None:
    log = tmp_path / "arglog.txt"
    log.write_text("gcc -c main.c -o main.o\ngcc -o main main.o -L. -l:libfoo.a\n")
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [])


# ---------------------------------------------------------------------------------------
# D8: notices cover all third-party code in the binary
# ---------------------------------------------------------------------------------------
def _definition(cid: str) -> dict:
    return json.loads((ROOT / "packaging" / "components" / f"{cid}.json").read_text())


@pytest.mark.xfail(
    strict=True,
    reason="R2-L1: AVL's binary contains LAPACK 3.10 routines "
    "(src/matrix-lapacksubs.f, BSD-3-Clause, compiled as an object file, not a static "
    "library); the definition, NOTICES.json and the payload carry no LAPACK notice or "
    "BSD-3-Clause text, although BSD-3-Clause requires binary redistributions to "
    "reproduce it",
)
def test_every_licence_in_the_avl_expression_has_a_notice_entry_and_text() -> None:
    d = _definition("avl")
    override = (ROOT / "licenses" / "policy.toml").read_text()
    expr = re.search(r'name = "avl"\nversions = \["3.52"\]\nexpression = "([^"]+)"', override)
    assert expr and "BSD-3-Clause" in expr.group(1)
    covered = {s["licence"].split(" ")[0] for s in d["build"]["static_libraries"]}
    notice_names = " ".join(s["name"] for s in d["build"]["static_libraries"])
    assert "BSD-3-Clause" in covered and "LAPACK" in notice_names


def test_eispack_entry_makes_no_licence_claim_and_is_left_to_the_owner() -> None:
    d = _definition("avl")
    e = next(s for s in d["build"]["static_libraries"] if s["name"].startswith("EISPACK"))
    assert e["licence"].startswith("NOASSERTION") and "no licence statement" in e["licence"]
    pol = (ROOT / "licenses" / "policy.toml").read_text()
    assert "EISPACK (netlib) carries no licence statement" in pol and "Flagged for" in pol
    design = (ROOT / "docs" / "design" / "component-manager.md").read_text()
    assert "EISPACK's missing licence statement (AVL)" in design  # listed under owner decisions
