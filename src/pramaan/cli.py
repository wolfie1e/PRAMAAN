"""``pramaan`` command line. Every sub-command is offline and deterministic for a fixed seed."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _paths(a: argparse.Namespace) -> tuple[Path, Path]:
    return Path(a.config), Path(a.out)


def _dump(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def cmd_run(a: argparse.Namespace) -> int:
    from pramaan.pipeline import run

    rep = run(
        Path(a.config),
        Path(a.sample),
        Path(a.scenarios),
        Path(a.out),
        scenarios=not a.no_scenarios,
        release_gate=not a.fast,
    )
    ok = (
        rep["audit"]["chain_verified"]
        and rep["determinism"]["deterministic"]
        and rep.get("certificates", {}).get("failed", 0) == 0
        and rep.get("scenarios_passed", 0) == rep.get("scenarios_total", 0)
    )
    print("RESULT:", "OK" if ok else "FAILED")
    return 0 if ok else 1


def cmd_generate(a: argparse.Namespace) -> int:
    from pramaan.pipeline import write_sample

    ev, lb = write_sample(Path(a.out), a.calls, a.seed, a.fault_rate)
    print(f"wrote {ev} and {lb}")
    return 0


def cmd_audit(a: argparse.Namespace) -> int:
    from pramaan.pipeline import audit_file

    _dump(audit_file(Path(a.config), Path(a.input), Path(a.out), policy_at=a.policy_at))
    return 0


def cmd_scenarios(a: argparse.Namespace) -> int:
    from pramaan.policy import load_policy_store
    from pramaan.semantic.evaluator import SemanticEvaluator
    from pramaan.sim import scenarios as SC

    d = Path(a.dir)
    if a.action == "generate":
        SC.write_all(d)
        print(f"wrote {len(SC.REGISTRY)} scenarios to {d}")
        return 0
    if not (d / "expected.json").exists():
        SC.write_all(d)
    cfg = Path(a.config)
    store, sem = load_policy_store(cfg), SemanticEvaluator.from_config(cfg)
    ids = a.ids or sorted(SC.REGISTRY)
    failed = 0
    for sid in ids:
        evs, exp = SC.load(d, sid)
        r = SC.run(sid, evs, exp, store, sem, cfg)
        failed += not r["passed"]
        print(f"{sid} {'PASS' if r['passed'] else 'FAIL'}  {r['title']}")
        for e in r["errors"]:
            print("    ", e)
    print(f"{len(ids) - failed}/{len(ids)} passed")
    return 1 if failed else 0


def cmd_replay(a: argparse.Namespace) -> int:
    from datetime import datetime

    from pramaan.audit.replay import determinism_check, policy_diff
    from pramaan.ingestion import read_jsonl
    from pramaan.policy import load_policy_store
    from pramaan.semantic.evaluator import SemanticEvaluator

    cfg = Path(a.config)
    store, sem = load_policy_store(cfg), SemanticEvaluator.from_config(cfg)
    events, q = read_jsonl(Path(a.input))
    out: dict[str, Any] = {"events": len(events), "quarantined": len(q)}
    out["determinism"] = determinism_check(events, store, sem, shuffles=a.shuffles)
    if a.policy_a and a.policy_b:
        out["policy_diff"] = policy_diff(
            events, store, sem, datetime.fromisoformat(a.policy_a), datetime.fromisoformat(a.policy_b)
        )
    _dump(out)
    return 0 if out["determinism"]["deterministic"] else 1


def cmd_verify_audit(a: argparse.Namespace) -> int:
    import os

    from pramaan.audit.certificate import check_all
    from pramaan.audit.chain import iter_records, verify

    anchor = json.loads(Path(a.anchor).read_text(encoding="utf-8")) if a.anchor else None
    key = os.environ.get("PRAMAAN_AUDIT_KEY")
    v = verify(Path(a.log), anchor=anchor, key=key.encode() if key else None)
    res: dict[str, Any] = {"chain": v.to_dict()}
    if v.ok:
        res["certificates"] = check_all(rec["body"].get("decision") for rec in iter_records(Path(a.log)))
    _dump(res)
    return 0 if v.ok and res.get("certificates", {}).get("failed", 1) == 0 else 1


def cmd_gate(a: argparse.Namespace) -> int:
    from pramaan.evaluation.release_gate import run_gate
    from pramaan.policy import load_policy_store
    from pramaan.semantic.evaluator import SemanticEvaluator

    cfg = Path(a.config)
    r = run_gate(
        load_policy_store(cfg),
        SemanticEvaluator.from_config(cfg),
        a.baseline,
        a.candidate,
        calls=a.calls,
        seed=a.seed,
    )
    _dump({k: r[k] for k in ("decision", "reasons", "baseline", "candidate")})
    return int(r["decision"] == "REJECT")


def cmd_benchmark(a: argparse.Namespace) -> int:
    from pramaan.bench import VOLUMES, run_benchmarks

    return run_benchmarks(
        Path(a.config), Path(a.out), full=a.full, workers=a.workers, volumes=tuple(a.volumes or VOLUMES)
    )


def cmd_adversarial(a: argparse.Namespace) -> int:
    from pramaan.adversarial import run_adversarial

    return run_adversarial(Path(a.config), Path(a.out))


def cmd_formal(a: argparse.Namespace) -> int:
    from pramaan.formal import run_formal

    return run_formal(Path(a.config), Path(a.out), bound=a.bound)


def cmd_model_eval(a: argparse.Namespace) -> int:
    from pramaan.evaluation.semantic_eval import run_model_eval

    return run_model_eval(Path(a.config), Path(a.data), Path(a.out))


def cmd_demo(a: argparse.Namespace) -> int:
    from pramaan.demo import run_demo

    return run_demo(Path(a.config))


def cmd_serve(a: argparse.Namespace) -> int:
    import uvicorn

    from pramaan.api import create_app

    if a.host not in {"localhost", "127.0.0.1", "::1"}:
        print("The synthetic simulator API requires a loopback host.", file=sys.stderr)
        return 2
    print(f"PRAMAAN workspace · http://{a.host if a.host != '::1' else '[::1]'}:{a.port}/", flush=True)
    uvicorn.run(
        create_app(Path(a.config), reports_dir=Path(a.reports) if a.reports else None),
        host=a.host,
        port=a.port,
        log_level="warning",
        workers=1,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pramaan", description=__doc__)
    p.add_argument(
        "--config", default=str(ROOT / "configs"), help="policy / tenant / trust / lexicon configuration"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("run", help="end-to-end: audit sample, verify chain, replay, scenarios, report")
    s.add_argument("--sample", default=str(ROOT / "data" / "sample"))
    s.add_argument("--scenarios", default=str(ROOT / "data" / "scenarios"))
    s.add_argument("--out", default=str(ROOT / "reports"))
    s.add_argument("--no-scenarios", action="store_true")
    s.add_argument("--fast", action="store_true", help="skip the release-gate scenario")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("generate", help="generate a labelled synthetic workload")
    s.add_argument("--calls", type=int, default=2000)
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--fault-rate", type=float, default=0.15)
    s.add_argument("--out", default=str(ROOT / "data" / "sample"))
    s.set_defaults(fn=cmd_generate)

    s = sub.add_parser("audit", help="Mode A audit of a JSONL event file")
    s.add_argument("input")
    s.add_argument("--out", default=str(ROOT / "reports" / "audit"))
    s.add_argument("--policy-at", default=None, help="pin policy resolution to this ISO timestamp (what-if)")
    s.set_defaults(fn=cmd_audit)

    s = sub.add_parser("scenarios", help="generate or run the mandatory scenarios")
    s.add_argument("action", choices=["generate", "run"])
    s.add_argument("ids", nargs="*")
    s.add_argument("--dir", default=str(ROOT / "data" / "scenarios"))
    s.set_defaults(fn=cmd_scenarios)

    s = sub.add_parser("replay", help="determinism check and optional policy what-if diff")
    s.add_argument("input")
    s.add_argument("--shuffles", type=int, default=3)
    s.add_argument("--policy-a")
    s.add_argument("--policy-b")
    s.set_defaults(fn=cmd_replay)

    s = sub.add_parser("verify-audit", help="verify a hash-chained decision log and every certificate in it")
    s.add_argument("log")
    s.add_argument("--anchor")
    s.set_defaults(fn=cmd_verify_audit)

    s = sub.add_parser("gate", help="release gate: candidate vs baseline simulated agent")
    s.add_argument("--baseline", default="v1", choices=("v1", "v2"))
    s.add_argument("--candidate", default="v2", choices=("v1", "v2"))
    s.add_argument("--calls", type=int, default=300)
    s.add_argument("--seed", type=int, default=15)
    s.set_defaults(fn=cmd_gate)

    s = sub.add_parser("benchmark", help="throughput / latency / memory at 100k, 833k and 1M calls/day")
    s.add_argument("--full", action="store_true", help="process full-day volumes (slow)")
    s.add_argument("--workers", type=int, default=0, help="shards (0 = up to 4 logical CPUs)")
    s.add_argument("--volumes", type=int, nargs="+", choices=(100_000, 833_333, 1_000_000))
    s.add_argument("--out", default=str(ROOT / "reports" / "benchmarks"))
    s.set_defaults(fn=cmd_benchmark)

    s = sub.add_parser("adversarial", help="adversarial / stress / malformed-input harness")
    s.add_argument("--out", default=str(ROOT / "reports" / "adversarial"))
    s.set_defaults(fn=cmd_adversarial)

    s = sub.add_parser("formal", help="Z3 bounded model of the authorization lifecycle + mutants + replay")
    s.add_argument("--bound", type=int, default=6)
    s.add_argument("--out", default=str(ROOT / "reports" / "formal"))
    s.set_defaults(fn=cmd_formal)

    s = sub.add_parser(
        "model-eval", help="semantic layer on dev and held-out corpora, ASR perturbation, ablations"
    )
    s.add_argument("--data", default=str(ROOT / "data" / "evaluation"))
    s.add_argument("--out", default=str(ROOT / "reports" / "model_eval"))
    s.set_defaults(fn=cmd_model_eval)

    s = sub.add_parser("demo", help="narrated Mode B gateway walk-through")
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("serve", help="local assurance website and simulator API")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--reports", help="directory for web audit and benchmark reports")
    s.set_defaults(fn=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    a = build_parser().parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    raise SystemExit(main())
