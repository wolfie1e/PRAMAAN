import pytest

from pramaan.domain.decisions import DecisionType, Enforcement, Mode, Obligation, Severity, Status
from pramaan.kernel.arbitration import arbitrate, gateway_outcome


def ob(status, enforcement, *, det=True, inv="INV-01", reason="R"):
    return Obligation(
        inv, "rule", Status(status), Severity.HIGH, Enforcement(enforcement), reason, deterministic=det
    )


@pytest.mark.parametrize(
    ("obs", "expected"),
    [
        ([], "ALLOW"),
        ([ob("SATISFIED", "BLOCK")], "ALLOW"),
        ([ob("VIOLATED", "FLAG")], "ALLOW"),
        ([ob("VIOLATED", "ESCALATE")], "ESCALATE"),
        ([ob("UNKNOWN", "DEFER"), ob("VIOLATED", "ESCALATE")], "DEFER"),
        ([ob("UNKNOWN", "BLOCK"), ob("VIOLATED", "DEFER")], "BLOCK"),  # fail closed on missing evidence
        ([ob("VIOLATED", "BLOCK"), ob("SATISFIED", "FLAG")], "BLOCK"),
    ],
)
def test_precedence(obs, expected):
    assert gateway_outcome(obs).value == expected


def test_probabilistic_findings_are_capped_at_escalate():
    assert gateway_outcome([ob("VIOLATED", "BLOCK", det=False)]) is DecisionType.ESCALATE
    assert gateway_outcome([ob("UNKNOWN", "DEFER", det=False)]) is DecisionType.ESCALATE
    # ...but cannot weaken a deterministic BLOCK
    assert (
        gateway_outcome([ob("VIOLATED", "BLOCK"), ob("SATISFIED", "FLAG", det=False)]) is DecisionType.BLOCK
    )


def test_retrospective_never_claims_prevention():
    v = arbitrate([ob("VIOLATED", "BLOCK")], Mode.RETROSPECTIVE)
    assert v.decision is DecisionType.FLAG_FOR_AUDIT and v.counterfactual is DecisionType.BLOCK
    assert v.violation_observed and not v.prevented


def test_enforcement_records_prevention_and_no_counterfactual():
    v = arbitrate([ob("VIOLATED", "BLOCK", inv="INV-12", reason="X")], Mode.ENFORCEMENT)
    assert v.decision is DecisionType.BLOCK and v.prevented and v.counterfactual is None
    assert v.violated_invariants == ["INV-12"] and v.reason_codes == ["X"]


def test_compliant_retrospective_decision_is_allow():
    v = arbitrate([ob("SATISFIED", "BLOCK")], Mode.RETROSPECTIVE)
    assert v.decision is DecisionType.ALLOW and v.counterfactual is DecisionType.ALLOW
