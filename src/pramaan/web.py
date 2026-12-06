"""Local operator workspace built on the same simulator and report pipeline."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from pramaan.audit.certificate import check_all
from pramaan.audit.chain import iter_records, verify
from pramaan.catalogue import CATALOGUE
from pramaan.pipeline import run
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim import scenarios
from pramaan.web_evidence import AuditIndex, audit_index, source_timeline

ASSETS = Path(__file__).with_name("web_assets")
LOG = logging.getLogger(__name__)
CSP = "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'none'"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _local(request: Request, *, write: bool = False) -> None:
    if urlsplit(str(request.url)).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(400, detail="Open the workspace on a loopback address.")
    if (
        write
        and request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
    ):
        raise HTTPException(415, detail="The workspace accepts JSON requests.")


def setup_workspace(
    app: FastAPI, config_dir: Path, store: PolicyStore, semantic: SemanticEvaluator, reports_dir: Path
) -> None:
    pointer = reports_dir / ".latest-workspace-audit.json"
    bundles = reports_dir / "workspace-audits"

    def active_report() -> Path:
        canonical = reports_dir / "report.json"
        identifier = (_read(pointer) or {}).get("id")
        if isinstance(identifier, str) and re.fullmatch(r"[0-9a-f]{32}", identifier):
            published = bundles / identifier / "report.json"
            if published.is_file() and (
                not canonical.is_file() or published.stat().st_mtime_ns >= canonical.stat().st_mtime_ns
            ):
                return published
        return canonical

    scenario_dir = config_dir.parent / "data" / "scenarios"
    sample_dir = config_dir.parent / "data" / "sample"
    audit_lock, scenario_lock = Lock(), Lock()
    audit = {"status": "idle", "message": ""}
    case_list = []
    for scenario_id, factory in sorted(scenarios.REGISTRY.items()):
        case = factory()
        case_list.append({"id": scenario_id, "title": case["title"], "expected": case["expected"]})

    app.mount("/workspace-assets", StaticFiles(directory=ASSETS), name="workspace-assets")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(ASSETS / "index.html", headers={"Content-Security-Policy": CSP})

    @app.get("/v1/workspace")
    def workspace(request: Request) -> dict[str, Any]:
        _local(request)
        return {
            "report": _read(active_report()),
            "scenarios": case_list,
            "policies": store.describe(),
            "invariants": {item.id: item.name for item in CATALOGUE.values()},
            "benchmarks": {
                "sampled": _read(reports_dir / "benchmarks" / "benchmark.json"),
                "full": _read(reports_dir / "benchmarks" / "benchmark-full.json"),
            },
            "checks": {
                "formal": _read(reports_dir / "formal" / "formal.json"),
                "robustness": _read(reports_dir / "adversarial" / "adversarial.json"),
                "semantic": _read(reports_dir / "model_eval" / "model_eval.json"),
                "coverage": (_read(reports_dir / "coverage-final.json") or {}).get("totals"),
            },
        }

    @app.get("/v1/workspace/report")
    def download_report(request: Request) -> FileResponse:
        _local(request)
        path = active_report()
        if not path.is_file():
            raise HTTPException(404, detail="Run the sample audit to create a report.")
        return FileResponse(path, media_type="application/json", filename="pramaan-audit.json")

    def open_audit(path: Path) -> AuditIndex | None:
        try:
            return audit_index(path)
        except FileNotFoundError:
            return None
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise HTTPException(409, detail="The recorded audit is incomplete or unreadable.") from exc

    @app.get("/v1/workspace/decisions")
    def decisions(
        request: Request,
        q: str = Query("", max_length=180),
        severity: str = Query("", max_length=24),
        outcome: str = Query("", max_length=24),
        tenant: str = Query("", max_length=128),
        invariant: str = Query("", max_length=12),
        flagged: bool = True,
        offset: int = Query(0, ge=0),
        limit: int = Query(25, ge=1, le=100),
    ) -> dict[str, Any]:
        _local(request)
        index = open_audit(active_report().with_name("decisions.audit.jsonl"))
        if index is None:
            return {"items": [], "matched": 0, "total": 0, "tenants": [], "offset": 0, "limit": limit}
        return index.search(
            query=q,
            severity=severity,
            outcome=outcome,
            tenant=tenant,
            invariant=invariant,
            flagged=flagged,
            offset=offset,
            limit=limit,
        )

    @app.get("/v1/workspace/decisions/{decision_id}")
    def inspect_decision(decision_id: str, request: Request) -> dict[str, Any]:
        _local(request)
        path = active_report()
        index = open_audit(path.with_name("decisions.audit.jsonl"))
        result = index.detail(decision_id) if index is not None else None
        if result is None or index is None:
            raise HTTPException(404, detail="This decision is not in the current audit.")
        fingerprint = (_read(path) or {}).get("source_events", {}).get("sha256")
        result["source"] = source_timeline(
            sample_dir / "events.jsonl", fingerprint, result["decision"], index
        )
        return result

    @app.get("/v1/workspace/artifacts/{name}")
    def download_artifact(name: str, request: Request) -> FileResponse:
        _local(request)
        snapshot = active_report().parent
        files = {
            "log": snapshot / "decisions.audit.jsonl",
            "anchor": snapshot / "decisions.anchor.json",
            "formal": reports_dir / "formal" / "formal.json",
            "robustness": reports_dir / "adversarial" / "adversarial.json",
        }
        path = files.get(name)
        if path is None or not path.is_file():
            raise HTTPException(404, detail="This evidence artifact is unavailable.")
        return FileResponse(path, filename=path.name)

    @app.post("/v1/workspace/verify")
    def verify_snapshot(request: Request) -> dict[str, Any]:
        _local(request, write=True)
        snapshot = active_report().parent
        log_path = snapshot / "decisions.audit.jsonl"
        anchor = _read(snapshot / "decisions.anchor.json")
        if anchor is None or not log_path.is_file():
            raise HTTPException(404, detail="An audit chain and anchor are required.")
        chain = verify(log_path, anchor=anchor)
        certificates = (
            check_all(rec["body"].get("decision") for rec in iter_records(log_path)) if chain.ok else None
        )
        return {"chain": chain.to_dict(), "certificates": certificates}

    @app.post("/v1/workspace/scenarios/{scenario_id}/run")
    def run_scenario(scenario_id: str, request: Request) -> dict[str, Any]:
        _local(request, write=True)
        factory = scenarios.REGISTRY.get(scenario_id)
        if factory is None:
            raise HTTPException(404, detail="Scenario not found.")
        if not scenario_lock.acquire(blocking=False):
            raise HTTPException(409, detail="A scenario is already running.")
        try:
            case = factory()
            return scenarios.run(scenario_id, case["events"], case, store, semantic, config_dir)
        finally:
            scenario_lock.release()

    def execute_audit() -> None:
        try:
            bundles.mkdir(parents=True, exist_ok=True)
            identifier = uuid4().hex
            with TemporaryDirectory(dir=bundles, prefix=".audit-") as directory:
                scratch = Path(directory)
                result = run(config_dir, sample_dir, scenario_dir, scratch)
                scratch.replace(bundles / identifier)
            # One atomic pointer update exposes only complete audit bundles.
            with TemporaryDirectory(dir=reports_dir, prefix=".publish-") as directory:
                manifest = Path(directory) / "latest.json"
                manifest.write_text(json.dumps({"id": identifier}), encoding="utf-8")
                manifest.replace(pointer)
            passed = (
                result["audit"]["chain_verified"]
                and result["certificates"]["failed"] == 0
                and result["determinism"]["deterministic"]
                and result["scenarios_passed"] == result["scenarios_total"]
            )
            status = "passed" if passed else "failed"
            message = "Sample audit complete." if passed else "The sample audit recorded failed checks."
        except Exception:
            LOG.exception("Sample audit failed")
            status, message = "failed", "Sample audit could not finish. See the PRAMAAN server log."
        with audit_lock:
            audit.update(status=status, message=message)

    @app.get("/v1/workspace/audit")
    def audit_status(request: Request) -> dict[str, str]:
        _local(request)
        with audit_lock:
            return audit.copy()

    @app.post("/v1/workspace/audit", status_code=202)
    def start_audit(request: Request, tasks: BackgroundTasks) -> dict[str, str]:
        _local(request, write=True)
        with audit_lock:
            if audit["status"] == "running":
                raise HTTPException(409, detail="A sample audit is already running.")
            audit.update(status="running", message="Sample audit in progress.")
            tasks.add_task(execute_audit)
            return audit.copy()
