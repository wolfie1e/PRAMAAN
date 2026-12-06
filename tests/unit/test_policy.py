from datetime import datetime

import pytest

from pramaan.policy.loader import PolicyError, safe_load_yaml
from tests.conftest import IST


def test_committed_policy_packs_validate(store):
    assert store.validate() == []


def test_unknown_tenant_or_lender_binding_resolves_to_nothing(store):
    assert store.resolve("tenant-alpha", "lender-z", datetime(2026, 12, 7, 11, tzinfo=IST)) is None
    assert store.resolve("tenant-nobody", "lender-a", datetime(2026, 12, 7, 11, tzinfo=IST)) is None


def test_effective_dating_switches_regulatory_pack(store):
    before = store.resolve("tenant-alpha", "lender-a", datetime(2026, 12, 7, 11, tzinfo=IST))
    after = store.resolve("tenant-alpha", "lender-a", datetime(2027, 1, 5, 11, tzinfo=IST))
    assert before is not None and after is not None and before.policy_version != after.policy_version


@pytest.mark.parametrize(
    "doc",
    [
        "a: &x [1]\nb: *x\n",  # aliases (billion-laughs vector) are refused
        "!!python/object/apply:os.system ['echo pwned']\n",  # no arbitrary object construction
    ],
)
def test_yaml_loader_refuses_unsafe_documents(tmp_path, doc):
    p = tmp_path / "p.yaml"
    p.write_text(doc, encoding="utf-8")
    with pytest.raises(PolicyError):
        safe_load_yaml(p)
