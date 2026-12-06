"""Loopback adapter for one trusted synthetic event producer."""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request

from pramaan import __version__
from pramaan.domain.events import EventType
from pramaan.gateway import Gateway, SafetyDB
from pramaan.ingestion.reader import MAX_LINE_BYTES, Quarantined, parse_line
from pramaan.kernel.engine import SELF_SOURCE
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.web import setup_workspace

GATEWAY_OWNED = frozenset(
    {
        EventType.AGENT_RESPONSE_APPROVED,
        EventType.TOOL_CALL_AUTHORIZED,
        EventType.TOOL_CALL_REJECTED,
        EventType.SETTLEMENT_OFFER_AUTHORIZED,
        EventType.POLICY_VIOLATION_DETECTED,
    }
)


def create_app(config_dir: Path, *, db_path: Path | None = None, reports_dir: Path | None = None) -> FastAPI:
    store = load_policy_store(config_dir)
    semantic = SemanticEvaluator.from_config(config_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with tempfile.TemporaryDirectory(prefix="pramaan-api-") as tmp:
            db = SafetyDB(db_path if db_path is not None else Path(tmp) / "safety.db")
            try:
                app.state.gateway = Gateway(store, semantic, db)
                yield
            finally:
                db.close()

    app = FastAPI(title="PRAMAAN Simulator", version=__version__, lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "mode": "simulated-enforcement"}

    @app.post("/v1/events")
    async def submit(request: Request) -> dict[str, Any]:
        if urlsplit(str(request.url)).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise HTTPException(400, detail={"reason": "LOOPBACK_REQUIRED"})
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(415, detail={"reason": "JSON_REQUIRED"})
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_LINE_BYTES:
                raise HTTPException(413, detail={"reason": "LINE_TOO_LARGE"})
            body.extend(chunk)
        event = parse_line(bytes(body), 1)
        if isinstance(event, Quarantined):
            raise HTTPException(422, detail={"reason": event.reason})
        if event.type in GATEWAY_OWNED or event.source.system == SELF_SOURCE:
            raise HTTPException(422, detail={"reason": "GATEWAY_OWNED_EVENT"})
        # One process owns the simulated state. No await between evaluation and commit.
        result = request.app.state.gateway.submit(event)
        return {
            "allowed": result.allowed,
            "decision": result.decision.to_dict() if result.decision else None,
            "authorization_id": result.authorization_id,
            "emitted": [item.model_dump(mode="json") for item in result.emitted],
            "commit": result.commit.reason if result.commit else None,
        }

    setup_workspace(app, config_dir, store, semantic, reports_dir or config_dir.parent / "reports")
    return app
