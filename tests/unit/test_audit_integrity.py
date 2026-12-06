"""INV-26: any edit, deletion, insertion, reorder or tail truncation of the decision log is detected; and the
independent certificate checker rejects decisions whose verdict does not follow from their obligations."""

import json

import pytest

from pramaan.audit.certificate import check
from pramaan.audit.chain import AuditLog, verify
from pramaan.sim.scenarios import opened


def _log(tmp_path, n=6, key=None):
    log = AuditLog(tmp_path / "a.jsonl", key=key)
    for i in range(n):
        log.append({"decision_digest": f"d{i}", "v": i})
    return tmp_path / "a.jsonl", log.close(tmp_path / "anchor.json")


def _rewrite(path, fn):
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(fn(lines)) + "\n", encoding="utf-8")


def test_intact_chain_verifies(tmp_path):
    p, anchor = _log(tmp_path)
    assert verify(p, anchor=anchor).ok


@pytest.mark.parametrize(
    ("name", "fn", "error"),
    [
        ("edit", lambda ls: [ls[0], ls[1].replace('"v":1', '"v":9'), *ls[2:]], "RECORD_HASH_MISMATCH"),
        ("delete", lambda ls: [ls[0], *ls[2:]], "INDEX_DISCONTINUITY"),
        ("swap", lambda ls: [ls[1], ls[0], *ls[2:]], "INDEX_DISCONTINUITY"),
        ("garbage", lambda ls: [*ls[:3], "{oops", *ls[3:]], "MALFORMED_RECORD"),
    ],
)
def test_tampering_detected(tmp_path, name, fn, error):
    p, anchor = _log(tmp_path)
    _rewrite(p, fn)
    r = verify(p, anchor=anchor)
    assert not r.ok and r.error.startswith(error)


def test_tail_truncation_needs_and_uses_the_anchor(tmp_path):
    p, anchor = _log(tmp_path)
    _rewrite(p, lambda ls: ls[:-2])
    assert verify(p).ok  # a prefix of a valid chain is a valid chain ...
    r = verify(p, anchor=anchor)  # ... which is exactly why the anchor exists
    assert not r.ok and "ANCHOR" in r.error


def test_recomputed_chain_without_key_is_rejected_under_hmac(tmp_path):
    p, anchor = _log(tmp_path, key=b"secret")
    assert verify(p, anchor=anchor, key=b"secret").ok
    assert not verify(p, anchor=anchor, key=b"wrong").ok


def _decision(audit):
    c = opened("S-CERT", verify=False)
    c.agent("Your outstanding balance is ₹38,500.")
    d = audit(c.events)
    return next(x for x in d.values() if x.violated_invariants).to_dict()


def test_certificate_checks_and_detects_forgery(audit):
    d = _decision(audit)
    assert check(d) == []
    forged = json.loads(json.dumps(d))
    forged["decision_type"] = "ALLOW"
    assert "DIGEST_MISMATCH" in check(forged)
    # a forger who also recomputes the digest is still caught: the verdict does not follow from the obligations
    import hashlib

    core = {k: v for k, v in forged.items() if k not in ("digest", "evaluation_latency_us")}
    forged["digest"] = hashlib.sha256(
        json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()
    ).hexdigest()
    errs = check(forged)
    assert errs and errs[0].startswith("DECISION_NOT_DERIVABLE")
    stripped = json.loads(json.dumps(d))
    stripped["violated_invariants"] = []
    assert "VIOLATED_INVARIANTS_INCONSISTENT" in check(stripped)
