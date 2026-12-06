"""Shared fixtures. Everything is synthetic and offline."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pramaan.audit.replay import run_engine
from pramaan.domain.decisions import Decision, Mode
from pramaan.domain.events import Event
from pramaan.gateway import Gateway, SafetyDB
from pramaan.policy import load_policy_store
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs"
IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2026, 12, 7, 11, 0, 0, tzinfo=IST)  # a Monday, 11:00 IST - inside every contact window


@pytest.fixture(scope="session")
def store() -> PolicyStore:
    return load_policy_store(CONFIG)


@pytest.fixture(scope="session")
def sem() -> SemanticEvaluator:
    return SemanticEvaluator.from_config(CONFIG)


def to_events(raw: list[dict[str, Any]]) -> list[Event]:
    return [Event.model_validate(e) for e in raw]


@pytest.fixture()
def audit(store: PolicyStore, sem: SemanticEvaluator) -> Callable[..., dict[str, Decision]]:
    """Mode A: run the auditor over builder events; return decisions keyed by event id."""

    def _run(
        raw: list[dict[str, Any]], *, mode: Mode = Mode.RETROSPECTIVE, policy_at: datetime | None = None
    ) -> dict[str, Decision]:
        return {d.event_id: d for d in run_engine(to_events(raw), store, sem, mode=mode, policy_at=policy_at)}

    return _run


@pytest.fixture()
def gateway(store: PolicyStore, sem: SemanticEvaluator, tmp_path: Path) -> Callable[[], Gateway]:
    made: list[Gateway] = []

    def _make() -> Gateway:
        g = Gateway(store, sem, SafetyDB(tmp_path / "safety.db"), measure_latency=False)
        made.append(g)
        return g

    yield _make
    for g in made:
        g.db.close()
