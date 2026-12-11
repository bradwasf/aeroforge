"""Unit tests for the pure helpers of scripts/generate_notices.py."""

from __future__ import annotations

import generate_notices as gn


def test_copyright_lines_skip_licence_boilerplate() -> None:
    apache_appendix = (
        "   (c) You must retain, in the Source form of any Derivative Works\n"
        "   Copyright [yyyy] [name of copyright owner]\n"
        "   the copyright notice and this permission notice\n"
    )
    mit = "MIT License\n\nCopyright (c) 2019 Jane Doe\nCopyright 2020-2024 The Foo Developers\n"
    lines = gn.copyright_lines([apache_appendix, mit, mit])
    assert lines == ["Copyright (c) 2019 Jane Doe", "Copyright 2020-2024 The Foo Developers"]


def test_text_key_ignores_whitespace_only_differences() -> None:
    assert gn.text_key("a  b\nc") == gn.text_key("a b c")
    assert gn.text_key("a b c") != gn.text_key("a b d")


def test_distributed_crates_exclude_dev_only_edges() -> None:
    meta = {
        "workspace_members": ["ws"],
        "resolve": {
            "nodes": [
                {
                    "id": "ws",
                    "deps": [
                        {"pkg": "normal", "dep_kinds": [{"kind": None}]},
                        {"pkg": "devonly", "dep_kinds": [{"kind": "dev"}]},
                        {"pkg": "build", "dep_kinds": [{"kind": "build"}]},
                    ],
                },
                {"id": "normal", "deps": [{"pkg": "transitive", "dep_kinds": [{"kind": None}]}]},
                {"id": "devonly", "deps": [{"pkg": "devtrans", "dep_kinds": [{"kind": None}]}]},
                {"id": "build", "deps": []},
                {"id": "transitive", "deps": []},
                {"id": "devtrans", "deps": []},
            ]
        },
    }
    assert gn.distributed_crate_ids(meta) == {"normal", "build", "transitive"}


def test_fence_survives_backticks_in_text() -> None:
    fenced = gn._fence("x\n```\ny")
    assert fenced.startswith("````text\n") and fenced.endswith("\n````")


def _fake_web(tmp_path, installed_react: str = "19.0.0"):  # type: ignore[no-untyped-def]
    import json

    web = tmp_path / "web"
    lock = {
        "packages": {
            "": {"name": "aeroforge-web", "license": "GPL-3.0-or-later"},
            "node_modules/react": {"version": "19.0.0", "license": "MIT",
                                   "resolved": "https://registry.npmjs.org/react/-/react-19.0.0.tgz"},
            "node_modules/vite": {"version": "8.0.0", "license": "MIT", "dev": True},
        }
    }
    (web / "node_modules" / "react").mkdir(parents=True)
    (web / "package-lock.json").write_text(json.dumps(lock))
    (web / "node_modules" / "react" / "package.json").write_text(
        json.dumps({"name": "react", "version": installed_react})
    )
    (web / "node_modules" / "react" / "LICENSE").write_text(
        "MIT License\n\nCopyright (c) Meta Platforms, Inc. and affiliates.\n\nPermission is hereby granted"
    )
    return web


def test_npm_components_take_the_production_closure_with_texts(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import license_audit as la

    comps = gn.npm_components(la.Policy.load(la.DEFAULT_POLICY), _fake_web(tmp_path))
    assert comps is not None
    assert [(c.name, c.version, c.declared, c.status) for c in comps] == [
        ("react", "19.0.0", "MIT", "pass")
    ]  # the dev-only package (vite) and the root entry are excluded
    assert comps[0].copyright_lines == ["Copyright (c) Meta Platforms, Inc. and affiliates."]
    assert comps[0].source == "npm registry"
    assert list(comps[0].licence_files) == ["LICENSE"]


def test_npm_components_refuse_a_node_modules_out_of_sync_with_the_lock(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import license_audit as la
    import pytest

    with pytest.raises(gn.NpmInstallError, match="npm ci"):
        gn.npm_components(la.Policy.load(la.DEFAULT_POLICY), _fake_web(tmp_path, "18.3.1"))


def test_npm_components_absent_without_a_web_lock(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import license_audit as la

    assert gn.npm_components(la.Policy.load(la.DEFAULT_POLICY), tmp_path / "web") is None
