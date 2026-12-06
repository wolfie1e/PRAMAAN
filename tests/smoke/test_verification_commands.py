"""Public entry points for all offline assurance tools."""

import json

from pramaan.cli import main
from tests.conftest import ROOT


def test_verification_commands(tmp_path):
    assert main(["formal", "--out", str(tmp_path / "formal")]) == 0
    formal = json.loads((tmp_path / "formal" / "formal.json").read_text(encoding="utf-8"))
    assert formal["authorization_reference"] == "unsat"
    assert len(formal["mutants"]) == 11
    assert all(r["gateway_replay"]["blocked"] for r in formal["mutants"].values())

    assert main(["adversarial", "--out", str(tmp_path / "stress")]) == 0
    stress = json.loads((tmp_path / "stress" / "adversarial.json").read_text(encoding="utf-8"))
    assert stress["total"] >= 20 and stress["passed"] == stress["total"]

    assert main(["model-eval", "--data", str(ROOT / "data" / "evaluation"), "--out", str(tmp_path)]) == 0
    model = json.loads((tmp_path / "model_eval.json").read_text(encoding="utf-8"))
    assert model["semantic"]["hybrid"]["heldout"]["examples"] == 48
    assert all(case["passed"] for case in model["asr"])
    assert model["policy_baselines"]["methods"]["PRAMAAN"]["checks"] > 0

    assert main(["demo"]) == 0


def test_benchmark_shard_aggregates_real_results():
    from pramaan.bench import _shard, _summarize
    from tests.conftest import CONFIG

    shard = _shard(CONFIG, 0, 5, 100_000, 47)
    result = _summarize([shard], 1.0)
    assert result["calls_processed"] == 5
    assert result["events"] > 5
    assert result["errors"] == 0
    assert set(result["event_kernel_us"]) == {"p50", "p95", "p99"}
