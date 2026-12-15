"""The installed example is generated from the public records, independent of cwd."""

import json
from pathlib import Path

import pytest
from api_client import api_client

from aeroforge.analyses.nodes._yaw import AileronYawData, wing_identity, yaw_updates
from aeroforge.cli import main
from aeroforge.model import load_aircraft
from aeroforge.reference.navion import reference_data, shivers_aileron
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService

SOURCE = Path(__file__).resolve().parents[1] / "data/reference/navion"


def test_installed_payload_matches_sources_exactly(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = reference_data()
    assert bundle == {
        "generated_by": "data/reference/navion/build_model.py",
        "model": json.loads((SOURCE / "navion.aircraft.json").read_bytes()),
        "sources": json.loads((SOURCE / "source-data.json").read_bytes())["sources"],
        "shivers": json.loads((SOURCE / "shivers-aileron.json").read_bytes()),
    }
    assert wing_identity(load_aircraft(bundle["model"])) == shivers_aileron()["wing_sha256"]
    bundle["model"].clear()
    assert reference_data()["model"]


def test_installed_calibration_rejects_edited_wing():
    doc = reference_data()["model"]
    doc["geometry"]["wings"]["wing"]["sections"][0]["chord"] *= 1.01
    with pytest.raises(ValueError, match="do not apply"):
        yaw_updates(
            load_aircraft(doc),
            0,
            0,
            0,
            0.1,
            dict(CY_delta_aileron=0, Cl_delta_aileron=-1, Cn_delta_aileron=0),
            dict(CL=0.4),
            roll_yaw_enabled=False,
            aileron=AileronYawData.model_validate(shivers_aileron()),
        )


def test_example_cli_and_http_share_one_graph(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    svc = AeroForgeService(tmp_path)
    with api_client(create_app(svc)) as client:
        for example in ("navion", "navion-unassisted"):
            pid = "cli-" + example
            assert main(["--home", str(tmp_path), "init", pid, "--example", example]) == 0
            response = client.post("/api/projects", json={"name": example, "example": example})
            assert response.status_code == 201, response.text
            assert svc.get_graph_definition(pid) == svc.get_graph_definition(example)
            assert svc.get_model(pid)["model"] == svc.get_model(example)["model"]

        assisted = svc.get_graph_definition("navion")
        settings = next(
            n["settings"]
            for n in assisted["definition"]["nodes"]
            if n["type"] == "aero.derivatives"
        )
        assert settings["roll_yaw"] and settings["lateral_buildup"]
        assert settings["aileron_yaw"] == shivers_aileron()
        settings["aileron_yaw"] = None
        assert assisted == svc.get_graph_definition("navion-unassisted")

        # Selecting the same model by file does not opt into experimental corrections.
        svc.create_project(
            "imported", model=reference_data()["model"], template="auto", by=svc.local_session()
        )
        for node in svc.get_graph_definition("imported")["definition"]["nodes"]:
            assert "aileron_yaw" not in node["settings"]
            assert "roll_yaw" not in node["settings"]


@pytest.mark.parametrize("extra", [{"model": {}}, {"template": "auto"}, {"example": "unknown"}])
def test_bad_example_rejected_before_creating_project(tmp_path, extra):
    svc = AeroForgeService(tmp_path)
    with api_client(create_app(svc)) as client:
        response = client.post(
            "/api/projects", json={"name": "conflict", "example": "navion", **extra}
        )
        assert response.status_code == 422, response.text
        assert not (svc.projects_dir / "conflict").exists()
