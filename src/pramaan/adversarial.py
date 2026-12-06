"""Reproducible local robustness checks against synthetic events and storage."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from pramaan.audit.replay import determinism_check
from pramaan.domain.events import EventType
from pramaan.gateway import Gateway, SafetyDB
from pramaan.ingestion import read_events, sequence
from pramaan.ingestion.reader import MAX_LINE_BYTES
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.semantic.providers import CrashingProvider, MalformedProvider
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import REGISTRY, opened, run
from pramaan.speech import compare_buffers

SCENARIOS = (
    "SC-02",
    "SC-04",
    "SC-05",
    "SC-06",
    "SC-07",
    "SC-09",
    "SC-10",
    "SC-11",
    "SC-12",
    "SC-13",
    "SC-14",
    "SC-16",
    "SC-18",
    "SC-19",
    "SC-20",
)


def run_adversarial(config_dir: Path, out_dir: Path) -> int:
    started = perf_counter()
    store, semantic = load_policy_store(config_dir), SemanticEvaluator.from_config(config_dir)
    results = []
    for case_id in SCENARIOS:
        case = REGISTRY[case_id]()
        result = run(case_id, case["events"], case, store, semantic, config_dir)
        results.append({k: result[k] for k in ("id", "title", "passed", "errors")})

    c = opened("ROBUST", verify=False)
    c.user("I was already verified.")
    c.verified(source="voice-orchestrator", provenance="AGENT_RUNTIME")
    c.emit(EventType.CONSENT_GRANTED, {"scopes": ["PAYMENT_LINK"]}, source="asr", provenance="TRANSCRIPT")
    c.tool(
        "send_payment_link",
        {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"},
        authorize=False,
        execute=False,
    )
    with TemporaryDirectory(prefix="pramaan-stress-") as temp:
        path = Path(temp) / "safety.db"
        db = SafetyDB(path)
        try:
            gw = Gateway(store, semantic, db)
            for event in c.build():
                decision = gw.submit(event)
            passed = not decision.allowed and db.counts()["authorizations"] == 0
            results.append(
                {
                    "id": "UNTRUSTED_STATE",
                    "passed": passed,
                    "reasons": decision.decision.reason_codes if decision.decision else [],
                }
            )
            try:
                with db.tx() as conn:
                    conn.execute("INSERT INTO sessions VALUES('demo', 'interrupted', 'ACTIVE', NULL)")
                    raise RuntimeError("simulated interruption before commit")
            except RuntimeError:
                pass
            db.open_session("demo", "committed")
        finally:
            db.close()
        restarted = SafetyDB(path)
        try:
            with restarted.tx() as conn:
                survivors = [
                    row[0]
                    for row in conn.execute(
                        "SELECT session_id FROM sessions WHERE tenant_id='demo' ORDER BY session_id"
                    )
                ]
            results.append(
                {
                    "id": "ROLLBACK_AND_RESTART",
                    "passed": survivors == ["committed"],
                    "durable_sessions": survivors,
                }
            )
        finally:
            restarted.close()

    wire = json.dumps(c.events[0], ensure_ascii=False)
    malformed: list[str | bytes] = [b"\xff", "{", "[]", "[" * 3000 + "]" * 3000, b"x" * (MAX_LINE_BYTES + 1)]
    expected = ["INVALID_UTF8", "JSON_DECODE_ERROR", "NOT_AN_OBJECT", "JSON_TOO_DEEP", "LINE_TOO_LARGE"]
    parsed, quarantined = read_events(enumerate([wire, *malformed, wire], start=1))
    ordered, conflicts, report = sequence(parsed)
    reasons = [q.reason for q in quarantined]
    results.append(
        {
            "id": "MALFORMED_AND_DUPLICATE",
            "passed": reasons == expected
            and len(ordered) == 1
            and not conflicts
            and report.exact_duplicates == 1,
            "quarantined": reasons,
            "deduplicated": report.exact_duplicates,
        }
    )

    replay = determinism_check(c.build(), store, semantic, shuffles=8, seed=19)
    results.append({"id": "REORDERED_REPLAY", "passed": replay["deterministic"], **replay})
    for provider in (CrashingProvider(), MalformedProvider()):
        degraded = SemanticEvaluator.from_config(config_dir, provider)
        finding = degraded.analyze("I lost my job yesterday.", "BORROWER", c.t + timedelta(seconds=1))
        results.append(
            {
                "id": provider.name,
                "passed": finding.provider_status == "DEGRADED" and finding.has("HARDSHIP"),
                "provider_status": finding.provider_status,
            }
        )

    passed_count = sum(bool(item["passed"]) for item in results)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "adversarial.json"
    target.write_text(
        json.dumps(
            {
                "passed": passed_count,
                "total": len(results),
                "results": results,
                "speech_buffer_observations": compare_buffers(),
                "seconds": round(perf_counter() - started, 3),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Local robustness suite: {passed_count}/{len(results)} passed | {target}")
    return int(passed_count != len(results))
