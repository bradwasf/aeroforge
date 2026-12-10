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
