"""End-to-end pipeline behind ``make run``.

1. load + validate policy packs (fail fast on contradictions / overlaps)
2. load the committed sample (or generate a fresh seeded one)
3. Mode A: sequence -> audit -> hash-chained decision log + anchor -> verify chain
4. detection quality vs generator ground truth
5. INV-24 determinism under shuffled input
6. the 20 mandatory scenarios, both modes
7. report.json + static dashboard.html
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pramaan import KERNEL_VERSION, __version__
from pramaan.audit.certificate import check_all
from pramaan.audit.chain import AuditLog, verify
from pramaan.audit.replay import determinism_check
from pramaan.domain.events import Event
from pramaan.evaluation.detection import evaluate
from pramaan.ingestion import read_jsonl, sequence
from pramaan.kernel.engine import Engine, decision_counts
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim import scenarios as SC
from pramaan.sim.world import Label, generate


def _log(msg: str) -> None:
    print(msg, flush=True)


def load_labels(path: Path) -> list[Label]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        Label(
            r["session_id"], r["tenant_id"], r["fault"], tuple(r["invariants"]), tuple(r.get("secondary", ()))
        )
        for r in raw
    ]


def write_sample(out_dir: Path, calls: int, seed: int, fault_rate: float) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    b = generate(calls, seed=seed, fault_rate=fault_rate)
    ev = out_dir / "events.jsonl"
    ev.write_text(
        "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in b.events),
        encoding="utf-8",
        newline="\n",
    )
    lb = out_dir / "labels.json"
    lb.write_text(
        json.dumps(
            [
                {
                    "session_id": x.session_id,
                    "tenant_id": x.tenant_id,
                    "fault": x.fault,
                    "invariants": list(x.invariants),
                    "secondary": list(x.secondary),
                }
                for x in b.labels
            ],
            indent=1,
        ),
        encoding="utf-8",
        newline="\n",
    )
    meta = {
        "calls": b.calls,
        "seed": seed,
        "fault_rate": fault_rate,
        "events": len(b.events),
        "by_lang": b.by_lang,
        "by_persona": b.by_persona,
        "by_fault": b.by_fault,
    }
    (out_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True), encoding="utf-8", newline="\n"
    )
    return ev, lb


def run(
    config_dir: Path,
    sample_dir: Path,
    scenario_dir: Path,
    out_dir: Path,
    *,
    scenarios: bool = True,
    release_gate: bool = True,
) -> dict[str, Any]:
    t_all = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "pramaan_version": __version__,
        "kernel_version": KERNEL_VERSION,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "disclaimer": "Engineering compliance-support system on synthetic data. Not a certified "
        "legal-compliance product; not affiliated with or endorsed by Yubi.",
    }
    _log(f"[1/7] policy  - loading packs from {config_dir}")
    store = load_policy_store(config_dir)
    sem = SemanticEvaluator.from_config(config_dir)
    report["policy"] = {
        "packs": [
            {
                "pack_id": p["pack_id"],
                "version": p["pack_version"],
                "kind": p["kind"],
                "effective_from": p["effective_from"],
                "effective_until": p["effective_until"],
                "rules": len(p["rules"]),
                "classification": p["source"]["classification"],
            }
            for p in store.describe()
        ]
    }

    events_path = sample_dir / "events.jsonl"
    if not events_path.exists():
        _log(f"[2/7] sample  - generating {events_path}")
        write_sample(sample_dir, 2000, 7, 0.15)
    t = time.perf_counter()
    baseline = events_path.stat()
    with events_path.open("rb") as source:
        source_hash = hashlib.file_digest(source, "sha256").hexdigest()
    events, quarantined = read_jsonl(events_path)
    current = events_path.stat()
    if (current.st_size, current.st_mtime_ns) == (baseline.st_size, baseline.st_mtime_ns):
        report["source_events"] = {"sha256": source_hash, "bytes": current.st_size}
    ordered, q2, seq_rep = sequence(events)
    t_ingest = time.perf_counter() - t
    _log(
        f"[2/7] ingest  - {len(events)} events parsed, {len(quarantined) + len(q2)} quarantined ({t_ingest:.2f}s)"
    )

    t = time.perf_counter()
    eng = Engine(store, sem)
    log = AuditLog(out_dir / "decisions.audit.jsonl")
    decisions = []
    for ev in ordered:
        d = eng.process(ev)
        if d is not None:
            decisions.append(d)
            log.append({"decision_digest": d.digest, "decision": d.to_dict()})
    for d in eng.finish():
        decisions.append(d)
        log.append({"decision_digest": d.digest, "decision": d.to_dict()})
    anchor = log.close(out_dir / "decisions.anchor.json")
    t_audit = time.perf_counter() - t
    lat = sorted(d.evaluation_latency_us for d in decisions if d.evaluation_latency_us is not None)

    def pct(p: float) -> float | None:
        return lat[min(len(lat) - 1, int(p * len(lat)))] if lat else None

    _log(
        f"[3/7] audit   - {len(decisions)} decisions in {t_audit:.2f}s "
        f"({len(ordered) / max(t_audit, 1e-9):.0f} events/s); chain head {anchor['head'][:16]}"
    )
    v = verify(out_dir / "decisions.audit.jsonl", anchor=anchor)
    _log(f"[3/7] verify  - audit chain {'OK' if v.ok else 'BROKEN: ' + str(v.error)} ({v.records} records)")
    # The chain covers measured latency too, so its head differs run to run; the decision-set digest covers
    # only the deterministic decision digests and must be identical on every machine (INV-24).
    set_digest = hashlib.sha256("".join(d.digest for d in decisions).encode()).hexdigest()
    _log(f"[3/7] digest  - decision-set digest {set_digest[:16]} (machine-independent)")
    cert = check_all([d.to_dict() for d in decisions])
    report["certificates"] = cert
    _log(
        f"[3/7] certify - independent checker re-derived {cert['checked']} decision certificates, "
        f"{cert['failed']} failed"
    )
    sessions = {(e.tenant_id, e.session_id) for e in ordered if e.session_id}
    counts = decision_counts(decisions)
    top = Counter(r for d in decisions for r in d.reason_codes).most_common(15)
    report["audit"] = {
        "events": len(events),
        "quarantined": [q.to_dict() for q in (quarantined + q2)][:50],
        "sequencing": seq_rep.to_dict(),
        "sessions": len(sessions),
        **counts,
        "top_reasons": top,
        "anchor": anchor,
        "decision_set_digest": set_digest,
        "chain_verified": v.ok,
        "seconds": round(t_audit, 3),
        "events_per_second": round(len(ordered) / max(t_audit, 1e-9), 1),
        "latency_us": {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99), "max": lat[-1] if lat else None},
    }
    meta_p = sample_dir / "meta.json"
    if meta_p.exists():
        report["sample"] = json.loads(meta_p.read_text(encoding="utf-8"))

    labels = load_labels(sample_dir / "labels.json")
    det = evaluate(decisions, labels, sessions).to_dict()
    report["detection"] = det
    _log(
        f"[4/7] detect  - in-sample recall {det['recall']} on {det['labels']} injected faults, "
        f"false-positive pairs {det['false_positive_pairs']}, clean false-alarm rate {det['clean_false_alarm_rate']}"
    )

    sub = ordered[: min(len(ordered), 4000)]
    det_chk = determinism_check(sub, store, sem, shuffles=2)
    report["determinism"] = det_chk
    _log(
        f"[5/7] replay  - INV-24 determinism over {det_chk['decisions']} decisions x {det_chk['shuffled_replays']} "
        f"shuffled replays: {'OK' if det_chk['deterministic'] else 'MISMATCH'}"
    )

    if scenarios:
        if not (scenario_dir / "expected.json").exists():
            SC.write_all(scenario_dir)
        results = []
        for sid in sorted(SC.REGISTRY):
            evs, exp = SC.load(scenario_dir, sid)
            if "release_gate" in exp.get("options", {}) and not release_gate:
                continue
            r = SC.run(sid, evs, exp, store, sem, config_dir)
            results.append(r)
            _log(f"[6/7] {sid}   - {'PASS' if r['passed'] else 'FAIL'}  {r['title']}")
            for e in r["errors"]:
                _log(f"          {e}")
        report["scenarios"] = [
            {k: v for k, v in r.items() if k not in ("decisions_mode_a", "decisions_mode_b")} for r in results
        ]
        report["scenarios_passed"] = sum(r["passed"] for r in results)
        report["scenarios_total"] = len(results)

    report["sample_decisions"] = [d.to_dict() for d in decisions if d.violation_observed][:40]
    report["seconds_total"] = round(time.perf_counter() - t_all, 2)
    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8", newline="\n"
    )
    from pramaan.dashboard import render

    (out_dir / "dashboard.html").write_text(render(report), encoding="utf-8", newline="\n")
    _log(
        f"[7/7] report  - {out_dir / 'report.json'} and {out_dir / 'dashboard.html'} "
        f"({report['seconds_total']}s total)"
    )
    return report


def audit_file(
    config_dir: Path, input_path: Path, out_dir: Path, *, policy_at: str | None = None
) -> dict[str, Any]:
    store = load_policy_store(config_dir)
    sem = SemanticEvaluator.from_config(config_dir)
    events, quarantined = read_jsonl(input_path)
    ordered, q2, rep = sequence(events)
    eng = Engine(store, sem, policy_at=datetime.fromisoformat(policy_at) if policy_at else None)
    out_dir.mkdir(parents=True, exist_ok=True)
    log = AuditLog(out_dir / "decisions.audit.jsonl")
    ds = []
    for d in eng.run(ordered):
        ds.append(d)
        log.append({"decision_digest": d.digest, "decision": d.to_dict()})
    anchor = log.close(out_dir / "decisions.anchor.json")
    with (out_dir / "quarantine.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for q in quarantined + q2:
            fh.write(json.dumps(q.to_dict()) + "\n")
    summary = {
        "input": str(input_path),
        "events": len(events),
        "quarantined": len(quarantined) + len(q2),
        "sequencing": rep.to_dict(),
        **decision_counts(ds),
        "anchor": anchor,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8", newline="\n")
    return summary


__all__ = ["Event", "audit_file", "run", "write_sample"]
