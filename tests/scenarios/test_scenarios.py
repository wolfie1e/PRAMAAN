"""The 20 mandatory scenarios, data-driven from the committed files, in both modes - plus a drift check that
the committed scenario files are exactly what the generator produces."""

import json
from pathlib import Path

import pytest

from pramaan.sim import scenarios as SC
from tests.conftest import CONFIG, ROOT

DATA = ROOT / "data" / "scenarios"
IDS = sorted(SC.REGISTRY)


def test_twenty_mandatory_scenarios_exist():
    assert [f"SC-{i:02d}" for i in range(1, 21)] == IDS


@pytest.mark.parametrize("sid", IDS)
def test_scenario(sid, store, sem):
    evs, exp = SC.load(DATA, sid)
    r = SC.run(sid, evs, exp, store, sem, CONFIG)
    assert r["passed"], r["errors"]


def test_committed_scenario_files_match_generator(tmp_path: Path):
    SC.write_all(tmp_path)
    for f in sorted(DATA.iterdir()):
        assert (tmp_path / f.name).read_bytes() == f.read_bytes(), (
            f"{f.name} drifted: run `pramaan scenarios generate`"
        )
    assert json.loads((DATA / "expected.json").read_text(encoding="utf-8")).keys() == set(IDS)
