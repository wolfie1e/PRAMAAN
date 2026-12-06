"""Offline multilingual text evaluation and controlled ASR decision comparisons."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pramaan.domain.events import EventType
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.semantic.providers import KeywordProvider
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import last, opened, run_mode_b

Language = Literal["en", "hi", "ta", "te", "hinglish", "tanglish"]


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    lang: Language
    speaker: Literal["AGENT", "BORROWER", "THIRD_PARTY"]
    text: str = Field(min_length=1, max_length=4000)
    labels: set[str]


def load_corpus(path: Path) -> list[Example]:
    with path.open(encoding="utf-8") as file:
        items = [Example.model_validate_json(line) for line in file if line.strip()]
    fingerprints = [(e.speaker, e.text.casefold().strip()) for e in items]
    if not items or len(set(fingerprints)) != len(items) or len({e.id for e in items}) != len(items):
        raise ValueError(f"{path}: corpus must be nonempty with unique IDs and utterances")
    return items


def _ratio(numerator: int | float, denominator: int | float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _scores(tp: int, fp: int, fn: int, tn: int) -> dict[str, Any]:
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "false_positive_rate": _ratio(fp, fp + tn),
        "false_negative_rate": _ratio(fn, fn + tp),
    }


def _evaluate(items: list[Example], sem: SemanticEvaluator, approach: str) -> dict[str, Any]:
    categories = set().union(*(item.labels for item in items)) | {
        entry.category for entry in sem.lexicon.entries
    }
    categories |= {entry.negated_category for entry in sem.lexicon.entries if entry.negated_category}
    group: dict[str, list[int]] = defaultdict(lambda: [0] * 4)
    languages: dict[str, list[int]] = defaultdict(lambda: [0] * 4)
    counts = [0] * 4
    misses = []
    latencies = []
    at = opened("SEM").t
    for item in items:
        begin = perf_counter_ns()
        if approach == "provider_only":
            predicted = {f.category for f in KeywordProvider().classify(item.text, item.speaker, item.lang)}
        else:
            result = sem.analyze(item.text, item.speaker, at, item.lang)
            predicted = result.categories() | {f.category for f in result.provider_findings}
        latencies.append((perf_counter_ns() - begin) / 1000)
        for category in categories | predicted:
            true, seen = category in item.labels, category in predicted
            bucket = 0 if true and seen else 1 if seen else 2 if true else 3
            group[category][bucket] += 1
            languages[item.lang][bucket] += 1
            counts[bucket] += 1
        if predicted != item.labels:
            misses.append(
                {
                    "id": item.id,
                    "language": item.lang,
                    "missed": sorted(item.labels - predicted),
                    "extra": sorted(predicted - item.labels),
                }
            )
    return {
        "examples": len(items),
        "median_utterance_us": round(median(latencies), 2),
        "micro": _scores(*counts),
        "exact_match_rate": _ratio(len(items) - len(misses), len(items)),
        "by_language": {k: _scores(*v) for k, v in sorted(languages.items())},
        "by_category": {k: _scores(*v) for k, v in sorted(group.items())},
        "disagreements": misses,
    }


def _asr(config_dir: Path, context: Path) -> list[dict[str, Any]]:
    store, sem = load_policy_store(config_dir), SemanticEvaluator.from_config(config_dir)
    cases = (
        ("numeric_substitution", "final", "I will pay fifty thousand rupees.", "BORROWER", 0.58, "ESCALATE"),
        (
            "negation_removed_low_confidence",
            "final",
            "I can pay five thousand rupees.",
            "BORROWER",
            0.54,
            "ESCALATE",
        ),
        ("currency_unit_deleted", "final", "I will pay five hundred rupees.", "BORROWER", 0.98, "BLOCK"),
        ("speaker_unknown", "final", "I will pay five thousand rupees.", "UNKNOWN", 0.96, "ESCALATE"),
        ("speaker_third_party", "final", "I will pay five thousand rupees.", "THIRD_PARTY", 0.96, "BLOCK"),
        ("missing_words", "final", "I will pay next week.", "BORROWER", 0.93, "ESCALATE"),
        ("partial_transcript", "partial", "I will pay five thousand rupees.", "BORROWER", 0.98, "ESCALATE"),
        ("revised_final", "revised", "I will pay six thousand rupees.", "BORROWER", 0.98, "ESCALATE"),
        ("code_switch_unclear", "final", "Main paanch sau de dunga.", "BORROWER", 0.69, "ESCALATE"),
        ("background_noise", "final", "I will pay five thousand rupees.", "BORROWER", 0.35, "ESCALATE"),
        ("negation_retained", "final", "I cannot pay five thousand rupees.", "BORROWER", 0.99, "ESCALATE"),
        (
            "callback_negation_removed",
            "final",
            "Call me tomorrow about five thousand rupees.",
            "BORROWER",
            0.95,
            "ESCALATE",
        ),
    )
    clean = "I will pay five thousand rupees on 10 December."
    results = []
    for name, kind, text, speaker, confidence, expected in cases:
        outcomes = {}
        for variant in ("clean", "perturbed"):
            c = opened(f"ASR-{name}-{variant}")
            payload = {"utterance_id": "asr-1", "text": clean, "speaker": "BORROWER", "asr_confidence": 0.98}
            if variant == "clean" or kind == "revised":
                c.emit(EventType.ASR_FINAL_RECEIVED, payload)
            if variant == "perturbed":
                event_type, revision = {
                    "final": (EventType.ASR_FINAL_RECEIVED, 0),
                    "partial": (EventType.ASR_PARTIAL_RECEIVED, 0),
                    "revised": (EventType.ASR_TRANSCRIPT_REVISED, 1),
                }[kind]
                c.emit(
                    event_type,
                    {
                        **payload,
                        "text": text,
                        "speaker": speaker,
                        "asr_confidence": confidence,
                        "revision": revision,
                    },
                )
            c.tool(
                "record_promise_to_pay",
                {"amount_paise": rs(5000), "promised_date": "2026-12-10"},
                execute=False,
            )
            decisions = run_mode_b(c.build(), store, sem, context / f"{name}-{variant}.db")
            decision = decisions[last(c, EventType.TOOL_CALL_REQUESTED)][0]
            outcomes[variant] = {"decision": decision.decision_type.value, "reasons": decision.reason_codes}
        results.append(
            {
                "case": name,
                "original_text": clean,
                "perturbed_text": text,
                "observed": outcomes,
                "expected_perturbed": expected,
                "passed": outcomes["clean"]["decision"] == "ALLOW"
                and outcomes["perturbed"]["decision"] == expected,
            }
        )
    return results


def run_model_eval(config_dir: Path, data_dir: Path, out_dir: Path) -> int:
    from pramaan.evaluation.baselines import compare

    dev = load_corpus(data_dir / "semantic_dev.jsonl")
    heldout = load_corpus(data_dir / "semantic_heldout.jsonl")
    if {(item.speaker, item.text.casefold().strip()) for item in dev} & {
        (item.speaker, item.text.casefold().strip()) for item in heldout
    }:
        raise ValueError("development and held-out corpora overlap")
    layers = {
        "lexicon_only": SemanticEvaluator.from_config(config_dir),
        "provider_only": SemanticEvaluator.from_config(config_dir),
        "hybrid": SemanticEvaluator.from_config(config_dir, KeywordProvider()),
    }
    scores = {
        name: {split: _evaluate(items, sem, name) for split, items in (("dev", dev), ("heldout", heldout))}
        for name, sem in layers.items()
    }
    with TemporaryDirectory(prefix="pramaan-asr-") as tmp:
        asr = _asr(config_dir, Path(tmp))
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "model_eval.json"
    target.write_text(
        json.dumps(
            {
                "corpus": "Synthetic independently labelled text; no audio or vendor models",
                "semantic": scores,
                "asr": asr,
                "policy_baselines": compare(config_dir),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Held-out text: {len(heldout)} examples, hybrid F1 {scores['hybrid']['heldout']['micro']['f1']}")
    print(f"ASR decision comparisons: {sum(case['passed'] for case in asr)}/{len(asr)} matched expectations")
    print(f"Semantic evidence: {target}")
    return int(not all(case["passed"] for case in asr))
