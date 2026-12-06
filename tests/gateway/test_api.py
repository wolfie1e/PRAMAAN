"""The local API validates events and calls the real Mode B gateway."""

from fastapi.testclient import TestClient

from pramaan.api import create_app
from pramaan.ingestion.reader import MAX_LINE_BYTES
from pramaan.sim.scenarios import opened
from tests.conftest import CONFIG


def test_stream_api(tmp_path):
    app = create_app(CONFIG, db_path=tmp_path / "api.db")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.post("/v1/events", content="{}").status_code == 415
        assert client.post("/v1/events", json={}).status_code == 422
        assert (
            client.post(
                "/v1/events",
                headers={"content-type": "application/json"},
                content=b"x" * (MAX_LINE_BYTES + 1),
            ).status_code
            == 413
        )
        c = opened("API")
        c.agent("Your outstanding balance is ₹38,500.", via_gateway=True)
        approved = next(e for e in c.events if e["type"] == "AGENT_RESPONSE_APPROVED")
        assert client.post("/v1/events", json=approved).json()["detail"]["reason"] == "GATEWAY_OWNED_EVENT"
        events = [e for e in c.events if e is not approved]
        for event in events:
            response = client.post("/v1/events", json=event)
            assert response.status_code == 200
            if event["type"] == "AGENT_RESPONSE_PROPOSED":
                assert response.json()["emitted"][0]["type"] == "AGENT_RESPONSE_APPROVED"
        assert response.json()["allowed"]
