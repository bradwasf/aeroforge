"""VC-15 measurement: memory used by bundle import on a huge pax header (before any signature check).

Usage (from the worktree root; DIR is a fresh empty directory, removed afterwards):
  uv run python -I validation/scripts/verify_components_pax.py make DIR/evil.tar 400
  uv run python -I validation/scripts/verify_components_pax.py import DIR/evil.tar
Measured 2026-12-10, macOS arm64: 419 440 640-byte bundle -> peak RSS 2 042 MiB (33 MiB before),
then SignatureError. The two steps run in separate processes so that building the file does not
count towards the import's peak.
"""
import io, resource, sys, tarfile
from pathlib import Path
mode, b = sys.argv[1], Path(sys.argv[2])
if mode == "make":
    with tarfile.open(b, "w", format=tarfile.PAX_FORMAT) as tf:
        ti = tarfile.TarInfo("index.json"); ti.size = 2
        ti.pax_headers = {"comment": "A" * (int(sys.argv[3]) << 20)}
        tf.addfile(ti, io.BytesIO(b"{}"))
    print("bundle bytes", b.stat().st_size); sys.exit()
from aeroforge.components.manager import ComponentManager
from aeroforge.components.bundle import import_bundle
base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
try:
    import_bundle(ComponentManager(b.parent / "store", trust_root=None), b)
except Exception as e:
    print("refused:", type(e).__name__, str(e)[:100])
print(f"peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20:.0f} MiB (before {base/2**20:.0f} MiB)")
