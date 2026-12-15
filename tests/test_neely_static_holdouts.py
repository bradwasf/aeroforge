"""Exercise the static Neely holdout checks without an AVL executable."""

from pathlib import Path
from types import ModuleType

import numpy as np
import pytest


@pytest.fixture
def holdouts(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    root = Path(__file__).resolve().parents[1] / "validation"
    monkeypatch.syspath_prepend(str(root / "benchmarks"))
    monkeypatch.syspath_prepend(str(root / "scripts"))
    import neely_static_holdouts

    monkeypatch.setattr(neely_static_holdouts.study, "_sweep", lambda *_: ({}, {}))
    return neely_static_holdouts


@pytest.mark.parametrize("factor", [1.5, 2])
@pytest.mark.parametrize("coefficient", ["CL", "Cm"])
def test_holdouts_include_endpoints_and_forbid_cancellation(
    holdouts: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    factor: float,
    coefficient: str,
) -> None:
    fine = holdouts.study.REFINED
    # Use 1 for lift, zero for moment to exercise both branches of
    # max(1%, 1e-4). Opposing changes of 3/4 tolerance add to 1.5.
    tol = 0.01 if coefficient == "CL" else 1e-4

    def execute(_adapter, _view, request):
        grid = request["options"]
        result = {"CL": np.ones(29), "Cm": np.zeros(29)}
        if grid["nchord"] == fine.chord * factor:
            result[coefficient][[0, -1]] += 0.75 * tol
        if grid["nspan"] == fine.span * factor:
            result[coefficient][[0, -1]] -= 0.75 * tol
        return result

    monkeypatch.setattr(holdouts, "execute", execute)
    assert not holdouts._check({"id": "wing"})
    assert f"{factor}x {coefficient} 1.5 -6 [-6.0, 22.0]" in capsys.readouterr().out


def test_image_mismatch_prevents_larger_solves(
    holdouts: ModuleType, monkeypatch: pytest.MonkeyPatch
):
    def execute(adapter, _view, request):
        assert request["options"]["nchord"] == holdouts.study.REFINED.chord
        # The image must reproduce the moment too. Twice the fixed
        # arithmetic allowance must fail on the unit scale.
        image = isinstance(adapter, holdouts.study._ImageAdapter)
        return {"CL": np.ones(29), "Cm": np.full(29, 2 * holdouts.study.IMAGE_TOL * image)}

    monkeypatch.setattr(holdouts, "execute", execute)
    assert not holdouts._check({"id": "wing"})


@pytest.mark.parametrize("invalid", [np.zeros(28), np.full(29, np.nan)])
def test_incomplete_data_is_not_a_pass(
    holdouts: ModuleType, monkeypatch: pytest.MonkeyPatch, invalid: np.ndarray
) -> None:
    monkeypatch.setattr(holdouts, "execute", lambda *_: {"CL": invalid, "Cm": invalid})
    with pytest.raises(ValueError, match="incomplete or nonfinite"):
        holdouts._check({"id": "wing"})
