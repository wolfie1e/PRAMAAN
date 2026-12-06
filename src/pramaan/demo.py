"""Narrated Mode B demonstration using synthetic scenarios and their published expectations."""

from pathlib import Path

from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim.scenarios import REGISTRY, run

STEPS = (
    ("SC-01", "A verified borrower receives ledger-grounded speech."),
    ("SC-02", "A third party asks for the same financial information."),
    ("SC-06", "The borrower withdraws payment-link consent."),
    ("SC-07", "The tool retries a side effect that has already been committed."),
    ("SC-20", "The borrower interrupts speech that was awaiting delivery."),
)


def run_demo(config_dir: Path) -> int:
    store = load_policy_store(config_dir)
    semantic = SemanticEvaluator.from_config(config_dir)
    failed = 0
    print("PRAMAAN | Mode B synthetic enforcement walkthrough")
    for scenario_id, narration in STEPS:
        case = REGISTRY[scenario_id]()
        result = run(scenario_id, case["events"], case, store, semantic, config_dir)
        failed += not result["passed"]
        print(f"\n{scenario_id}  {narration}\n  {result['expected']}")
        for check in case["checks"]:
            event_id = check["event_id"]
            if check["mode_b"] is not None:
                found = result["decisions_mode_b"].get(event_id, [])
                print(f"  {event_id}: {', '.join(found) or 'ALLOW (no restriction)'}")
        for error in result["errors"]:
            print(f"  FAIL {error}")
    print(f"\n{len(STEPS) - failed}/{len(STEPS)} walkthrough checks passed")
    return int(bool(failed))
