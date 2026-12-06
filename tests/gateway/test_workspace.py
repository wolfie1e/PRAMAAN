"""Exercise the website entry point, report storage and real scenario actions."""

import json

from fastapi.testclient import TestClient

from pramaan.api import create_app
from tests.conftest import CONFIG


def test_workspace_serves_assets_and_runs_a_real_scenario(tmp_path):
    app = create_app(CONFIG, reports_dir=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        page = client.get("/")
        assert page.status_code == 200 and "PRAMAAN" in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert client.get("/workspace-assets/site.js").status_code == 200

        data = client.get("/v1/workspace").json()
        assert data["report"] is None
        assert len(data["scenarios"]) == 20 and data["invariants"]["INV-01"]
        assert client.get("/v1/workspace/report").status_code == 404

        result = client.post("/v1/workspace/scenarios/SC-01/run", json={}).json()
        assert result["id"] == "SC-01" and result["passed"]
        assert result["decisions_mode_a"] and result["decisions_mode_b"]
        assert client.post("/v1/workspace/scenarios/unknown/run", json={}).status_code == 404
        assert client.post("/v1/workspace/scenarios/SC-01/run", content="{}").status_code == 415


def test_workspace_publishes_generated_report(monkeypatch, tmp_path):
    def generate(config, sample, scenarios, scratch):
        report = {
            "audit": {"chain_verified": True},
            "determinism": {"deterministic": True},
            "certificates": {"failed": 0},
            "scenarios_total": 20,
            "scenarios_passed": 20,
        }
        (scratch / "report.json").write_text(json.dumps(report), encoding="utf-8")
        for name in ("dashboard.html", "decisions.anchor.json", "decisions.audit.jsonl"):
            (scratch / name).touch()
        return report

    (tmp_path / "report.json").write_text('{"previous":true}', encoding="utf-8")
    monkeypatch.setattr("pramaan.web.run", generate)
    app = create_app(CONFIG, reports_dir=tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        started = client.post("/v1/workspace/audit", json={})
        assert (tmp_path / "report.json").read_text(encoding="utf-8") == '{"previous":true}'
        assert started.status_code == 202 and started.json()["status"] == "running"
        assert client.get("/v1/workspace/audit").json()["status"] == "passed"
        report = client.get("/v1/workspace/report")
        assert report.headers["content-disposition"].startswith("attachment;")
        assert report.json()["scenarios_passed"] == 20
