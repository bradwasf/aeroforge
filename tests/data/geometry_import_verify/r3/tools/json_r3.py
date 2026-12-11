"""R3-B4: glTF JSON shapes that avoid or stress the pre-count of ``[``, ``{`` and ``,``
(round-3 verifier). Uses round 2's child probe (``gltf_fuzz.run_case``).

Cases:
- ``string_60MB``: one ``extras`` string of 60 MB (no separators inside).
- ``number_60MB``: one 60 MB integer literal.
- ``escapes_60MB``: a string of ``\\u00e9`` escapes.
- ``nest_999k``: 999 999 nested arrays (just under the 1 M value limit).
- ``nodes_trs_100k`` / ``nodes_trs_60k``: legitimate scenes at or under ``max_gltf_nodes``. Each
  node has translation, rotation and scale (~16 separators per node).

Usage: python json_r3.py <outdir>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "r2" / "tools"))
import gltf_fuzz as G


def cases() -> list[G.Case]:
    d = G.base_doc(uri=G.data_uri(G.base_blob()))
    pre = json.dumps(d)[:-1] + ', "extras": '
    mb = 60 * 2**20
    out = [
        G.Case("R3B4", "string_60MB", (pre + '"' + "a" * mb + '"}').encode(), "gltf"),
        G.Case("R3B4", "number_60MB", (pre + "1" * mb + "}").encode(), "gltf"),
        G.Case("R3B4", "escapes_60MB", (pre + '"' + "\\u00e9" * (mb // 6) + '"}').encode(), "gltf"),
        G.Case("R3B4", "nest_999k", (pre + "[" * 999_000 + "]" * 999_000 + "}").encode(), "gltf"),
    ]
    for n in (100_000, 60_000):
        dd = json.loads(json.dumps(d))
        node = {"mesh": 0, "translation": [0.5, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0]}  # fmt: skip
        dd["nodes"] = [dict(node, translation=[3.0 * i, 0.0, 0.0]) for i in range(n)]
        dd["scenes"] = [{"nodes": list(range(n))}]
        out.append(G.Case("R3B4", f"nodes_trs_{n // 1000}k", json.dumps(dd).encode(), "gltf"))
    return out


if __name__ == "__main__":
    work = Path(sys.argv[1])
    work.mkdir(parents=True, exist_ok=True)
    for c in cases():
        row = G.run_case(c, work, timeout=120.0, rss_limit_mb=2500.0)
        row["limit_mb"] = 10 * row["bytes"] / 2**20 + 100
        print(json.dumps(row), flush=True)
