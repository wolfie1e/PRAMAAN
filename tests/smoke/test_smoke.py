"""End-to-end through the CLI on a small seeded sample (what `make run` does, smaller)."""

import json

import pytest

from pramaan.cli import main
from tests.conftest import ROOT

pytestmark = pytest.mark.smoke


def test_cli_run_end_to_end(tmp_path):
    sample, out = tmp_path / "sample", tmp_path / "reports"
    assert main(["generate", "--calls", "120", "--seed", "5", "--out", str(sample)]) == 0
    rc = main(
        [
            "run",
            "--sample",
            str(sample),
            "--scenarios",
            str(ROOT / "data" / "scenarios"),
            "--out",
            str(out),
            "--fast",
        ]
    )
    rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert rc == 0
    assert rep["audit"]["chain_verified"] and rep["determinism"]["deterministic"]
    assert rep["certificates"]["failed"] == 0
    assert rep["scenarios_passed"] == rep["scenarios_total"] == 19  # --fast skips the release-gate scenario
    html = (out / "dashboard.html").read_text(encoding="utf-8")
    assert "PRAMAAN" in html and "not affiliated" in html
    assert (
        main(
            [
                "verify-audit",
                str(out / "decisions.audit.jsonl"),
                "--anchor",
                str(out / "decisions.anchor.json"),
            ]
        )
        == 0
    )


def test_cli_audit_quarantines_hostile_file(tmp_path):
    f = tmp_path / "hostile.jsonl"
    f.write_text('{"broken\n[1]\n' + '{"a":' * 3000 + "\n", encoding="utf-8")
    assert main(["audit", str(f), "--out", str(tmp_path / "o")]) == 0
    s = json.loads((tmp_path / "o" / "summary.json").read_text(encoding="utf-8"))
    assert s["events"] == 0 and s["quarantined"] == 3
