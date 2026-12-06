"""Exercise pagination, tenant-scoped timelines and independent rechecks."""

import hashlib
import json
import shutil

from fastapi.testclient import TestClient

from pramaan.api import create_app
from pramaan.audit.chain import AuditLog
from pramaan.domain.events import Event
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim.scenarios import run_mode_a, sc02
from tests.conftest import CONFIG


def test_workspace_indexes_full_log_and_links_only_fingerprinted_evidence(tmp_path):
    config = shutil.copytree(CONFIG, tmp_path / "configs")
    sample = tmp_path / "data" / "sample"
    sample.mkdir(parents=True)
    source = sample / "events.jsonl"
    events = sc02()["events"]
    with source.open("w", encoding="utf-8", newline="\n") as wire:
        for event in events:
            wire.write(json.dumps(event) + "\n")
    report_dir = tmp_path / "reports"
    log = AuditLog(report_dir / "decisions.audit.jsonl")
    store, semantic = load_policy_store(config), SemanticEvaluator.from_config(config)
    decisions = run_mode_a([Event.model_validate(event) for event in events], store, semantic)
    for decision in decisions.values():
        log.append({"decision": decision.to_dict()})
    log.close(report_dir / "decisions.anchor.json")
    (report_dir / "report.json").write_text(
        json.dumps(
            {
                "source_events": {"sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
            }
        ),
        encoding="utf-8",
    )

    with TestClient(create_app(config, reports_dir=report_dir), base_url="http://127.0.0.1") as client:
        url = "/v1/workspace/decisions"
        first = client.get(url, params={"flagged": False, "limit": 1}).json()
        second = client.get(url, params={"flagged": False, "limit": 1, "offset": 1}).json()
        assert first["total"] == first["matched"] == len(decisions)
        assert first["items"][0]["decision_id"] != second["items"][0]["decision_id"]
        filtered = client.get(url, params={"invariant": "INV-02"}).json()
        assert filtered["matched"] >= 1 and filtered["total"] == len(decisions)
        decision = filtered["items"][0]
        detail_url = f"{url}/{decision['decision_id']}"
        detail = client.get(detail_url).json()
        assert detail["certificate"]["failed"] == 0
        assert detail["source"]["status"] == "matched"
        assert any(
            item["event_id"] == decision["event_id"] and item["cited"] for item in detail["source"]["items"]
        )
        assert all(row["tenant_id"] == decision["tenant_id"] for row in detail["related"])
        assert client.get("/v1/workspace/artifacts/anchor").status_code == 200
        check = client.post("/v1/workspace/verify", json={}).json()
        assert check["chain"]["ok"] and check["certificates"]["failed"] == 0
        source.write_bytes(source.read_bytes() + b"\n")
        changed = client.get(detail_url).json()
        assert changed["source"]["status"] == "mismatch"
        assert client.get(url + "/unknown").status_code == 404
        replay = client.post("/v1/workspace/scenarios/SC-02/run", json={}).json()
        assert replay["passed"] and replay["checkpoints"]
        assert all(row["passed"] for row in replay["checkpoints"])
