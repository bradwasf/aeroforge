"""D-021: python-control is an optional extra; aeroforge.control must fail with a clear message without it."""

import subprocess
import sys
import textwrap


def test_aeroforge_control_without_python_control_gives_install_hint() -> None:
    code = textwrap.dedent(
        """
        import sys

        class _Block:
            def find_spec(self, name, path=None, target=None):
                if name == "control" or name.startswith("control."):
                    raise ImportError("blocked for test")
                return None

        sys.meta_path.insert(0, _Block())
        try:
            import aeroforge.control  # noqa: F401
        except ImportError as exc:
            print(str(exc))
            sys.exit(0)
        sys.exit(1)
        """
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    assert "aeroforge[control]" in out.stdout


def test_base_package_import_does_not_load_python_control_or_matplotlib() -> None:
    code = "import sys, aeroforge; print('control' in sys.modules, 'matplotlib' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False False"
