"""Process-sharded streaming audit benchmark for independent synthetic borrowers."""

from __future__ import annotations

import json
import math
import os
import platform
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from time import perf_counter, perf_counter_ns, process_time

import psutil

from pramaan.audit.certificate import check
from pramaan.domain.events import Event
from pramaan.ingestion import sequence
from pramaan.kernel.engine import Engine
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim.builder import IST
from pramaan.sim.world import Batch, SimAgent

VOLUMES = (100_000, 833_333, 1_000_000)
WINDOWS = (2_000, 4_000, 6_000)
DAY = date(2026, 12, 3)


@dataclass
class Shard:
    calls: int = 0
    events: int = 0
    decisions: int = 0
    flagged: int = 0
    errors: int = 0
    certificate_samples: int = 0
    peak_rss: int = 0
    cpu_seconds: float = 0.0
    event_us: Counter[int] = field(default_factory=Counter)
    call_us: Counter[int] = field(default_factory=Counter)


def _shard(config: Path, offset: int, calls: int, population: int, seed: int) -> Shard:
    process = psutil.Process()
    store, semantic = load_policy_store(config), SemanticEvaluator.from_config(config)
    start = datetime.combine(DAY, datetime.min.time(), IST) + timedelta(hours=9, minutes=30)
    sim = SimAgent(seed=seed + offset, fault_rate=0.15)
    result = Shard()
    cpu_start = process_time()
    for index in range(-12, calls):
        warmup = index < 0
        i = offset + max(0, index)
        if index == 0:
            cpu_start = process_time()
        when = start + timedelta(seconds=i * 28_800 // population)
        batch = Batch()
        sim.call(sim.account(i), when, f"BENCH-{seed}-{i}", batch)
        began = perf_counter_ns()
        events, quarantined, _ = sequence(Event.model_validate(raw) for raw in batch.events)
        engine = Engine(store, semantic, measure_latency=False)
        for event in events:
            tick = perf_counter_ns()
            decision = engine.process(event)
            if warmup:
                continue
            result.event_us[(perf_counter_ns() - tick) // 1000] += 1
            if decision is not None:
                result.decisions += 1
                result.flagged += decision.violation_observed
                if result.decisions % 200 == 1:
                    result.certificate_samples += 1
                    result.errors += bool(check(decision.to_dict()))
        final = engine.finish()
        if warmup:
            continue
        result.decisions += len(final)
        result.flagged += sum(decision.violation_observed for decision in final)
        result.calls += 1
        result.events += len(events)
        result.errors += len(quarantined)
        result.call_us[(perf_counter_ns() - began) // 1000] += 1
        if result.calls % 64 == 1 or result.calls == calls:
            mi = process.memory_info()
            result.peak_rss = max(result.peak_rss, getattr(mi, "peak_wset", mi.rss))
    result.cpu_seconds = process_time() - cpu_start
    return result


def _latencies(values: Counter[int]) -> dict[str, int]:
    ordered = sorted(values.items())
    ranks = [math.ceil(values.total() * p) for p in (0.5, 0.95, 0.99)]
    result: dict[str, int] = {}
    seen = 0
    for value, count in ordered:
        seen += count
        while len(result) < len(ranks) and seen >= ranks[len(result)]:
            result[("p50", "p95", "p99")[len(result)]] = value
    return result


def _summarize(shards: list[Shard], seconds: float) -> dict[str, object]:
    events, calls = sum(s.events for s in shards), sum(s.calls for s in shards)
    event_times: Counter[int] = Counter()
    call_times: Counter[int] = Counter()
    for shard in shards:
        event_times.update(shard.event_us)
        call_times.update(shard.call_us)
    cpu = sum(s.cpu_seconds for s in shards)
    return {
        "calls_processed": calls,
        "events": events,
        "decisions": sum(s.decisions for s in shards),
        "flagged_decisions": sum(s.flagged for s in shards),
        "certificate_samples": sum(s.certificate_samples for s in shards),
        "errors": sum(s.errors for s in shards),
        "seconds": round(seconds, 3),
        "events_per_second": round(events / seconds, 1),
        "calls_per_second": round(calls / seconds, 1),
        "event_kernel_us": _latencies(event_times),
        "call_audit_us": _latencies(call_times),
        "worker_cpu_seconds": round(cpu, 3),
        "cpu_cores_equivalent": round(cpu / seconds, 2),
        "max_worker_peak_rss_mib": round(max(s.peak_rss for s in shards) / 2**20, 2),
        "sum_worker_high_water_rss_mib": round(sum(s.peak_rss for s in shards) / 2**20, 2),
    }


def run_benchmarks(
    config_dir: Path,
    out_dir: Path,
    *,
    full: bool = False,
    workers: int = 0,
    volumes: tuple[int, ...] = VOLUMES,
) -> int:
    if workers < 0 or any(v not in VOLUMES for v in volumes) or not volumes:
        raise ValueError("invalid worker count or benchmark volume")
    workers = workers or min(os.cpu_count() or 1, 4)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / ("benchmark-full.json" if full else "benchmark.json")
    runs: list[dict[str, object]] = []
    report = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "ram_mib": round(psutil.virtual_memory().total / 2**20),
        "requested_workers": workers,
        "mode": "full-volume" if full else "sampled",
        "scope": "generation, schema, per-borrower sequencing, Mode A engine and sampled certificate checks",
        "exclusions": [
            "disk I/O",
            "ASR and TTS",
            "external provider inference",
            "shared-borrower contention",
        ],
        "fault_rate": 0.15,
        "day": DAY.isoformat(),
        "warmup_calls_per_worker": 12,
        "runs": runs,
    }
    failed = False
    for volume in volumes:
        total = volume if full else WINDOWS[VOLUMES.index(volume)]
        n = min(total, workers)
        with ProcessPoolExecutor(max_workers=n) as pool:
            for repeat in range(1 if full else 2):
                start = perf_counter()
                seed = 47 + repeat
                futures = [
                    pool.submit(
                        _shard,
                        config_dir,
                        total * i // n,
                        total * (i + 1) // n - total * i // n,
                        volume,
                        seed,
                    )
                    for i in range(n)
                ]
                result = _summarize([f.result() for f in futures], perf_counter() - start)
                runs.append(
                    {
                        "daily_calls": volume,
                        "daily_average_events_per_second_at_50_events": round(volume * 50 / 86_400, 2),
                        "repeat": repeat + 1,
                        "seed": seed,
                        "workers": n,
                        **result,
                    }
                )
                failed |= result["errors"] != 0 or result["calls_processed"] != total
                target.write_text(json.dumps(report, indent=2), encoding="utf-8")
                print(
                    f"{volume:,}/day | processed {total:,} calls | repeat {repeat + 1} | "
                    f"{result['events_per_second']:,} events/s | {result['seconds']}s",
                    flush=True,
                )
    print(f"Benchmark evidence: {target}")
    return int(failed)
