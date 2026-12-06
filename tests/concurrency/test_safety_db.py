"""Linearisability of the shared safety primitives under real thread and process contention."""

import multiprocessing as mp
import threading
from datetime import datetime, timedelta

import pytest

from pramaan.gateway import SafetyDB
from tests.conftest import IST

pytestmark = pytest.mark.concurrency
T = datetime(2026, 12, 7, 11, 0, tzinfo=IST)


def _race(n, fn):
    barrier = threading.Barrier(n)
    out, errs = [], []
    lock = threading.Lock()

    def run(i):
        try:
            barrier.wait(timeout=30)
            r = fn(i)
            with lock:
                out.append(r)
        except Exception as e:  # pragma: no cover - surfaced by the assertion below
            with lock:
                errs.append(repr(e))

    ts = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    assert not errs, errs
    return out


def _db(tmp_path):
    return SafetyDB(tmp_path / "s.db")


def test_contact_budget_40_threads_budget_3(tmp_path):
    db = _db(tmp_path)
    budgets = [(T - timedelta(days=1), 3, 3)]
    res = _race(
        40,
        lambda i: db.reserve_contact(
            tenant="t",
            lender="l",
            borrower="b",
            channel="VOICE",
            at=T + timedelta(seconds=i),
            reservation_id=f"r{i}",
            budgets=budgets,
        ),
    )
    assert sum(r.ok for r in res) == 3
    db.close()


def _authorize(db, auth="A1", key="t1"):
    db.open_session("t", "S")
    return db.issue_authorization(
        tenant="t",
        lender="l",
        borrower="b",
        session_id="S",
        authorization_id=auth,
        tool_call_id=key,
        tool="send_payment_link",
        args_hash="h",
        account_id="acc",
        issued_at=T,
        expires_at=T + timedelta(seconds=120),
        ledger_version=None,
    )


def test_single_use_authorization_consumed_exactly_once(tmp_path):
    db = _db(tmp_path)
    assert _authorize(db).ok
    res = _race(
        24,
        lambda i: db.consume(
            tenant="t",
            authorization_id="A1",
            tool_call_id="t1",
            args_hash="h",
            idempotency_key=f"k{i}",
            at=T + timedelta(seconds=5),
            grace_s=60,
        ),
    )
    assert sum(r.ok for r in res) == 1
    assert {r.reason for r in res if not r.ok} == {"AUTHORIZATION_ALREADY_CONSUMED"}
    db.close()


def test_idempotency_key_executes_at_most_once(tmp_path):
    db = _db(tmp_path)
    for i in range(16):
        _authorize(db, auth=f"A{i}", key=f"t{i}")
    res = _race(
        16,
        lambda i: db.consume(
            tenant="t",
            authorization_id=f"A{i}",
            tool_call_id=f"t{i}",
            args_hash="h",
            idempotency_key="SAME",
            at=T + timedelta(seconds=5),
            grace_s=60,
        ),
    )
    assert sum(r.ok for r in res) == 1
    assert {r.reason for r in res if not r.ok} == {"DUPLICATE_SIDE_EFFECT"}
    db.close()


@pytest.mark.parametrize("trial", range(20))
def test_revocation_races_execution_never_both(tmp_path, trial):
    """Either execution linearises before revocation or the attempt is refused."""
    db = SafetyDB(tmp_path / f"r{trial}.db")
    _authorize(db)
    order = []
    lock = threading.Lock()

    def consume(_):
        r = db.consume(
            tenant="t",
            authorization_id="A1",
            tool_call_id="t1",
            args_hash="h",
            idempotency_key="k",
            at=T + timedelta(seconds=5),
            grace_s=60,
        )
        with lock:
            order.append(("exec", r.ok))
        return r

    def revoke(_):
        db.revoke_consent("t", "l", "b")
        with lock:
            order.append(("revoke", True))

    _race(2, lambda i: (consume if i == 0 else revoke)(i))
    executed = dict(order)["exec"]
    status = db._conn().execute("SELECT status FROM authorizations").fetchone()[0]
    assert (executed and status == "CONSUMED") or (not executed and status == "REVOKED")
    db.close()


def _proc_reserve(path, i, q):
    db = SafetyDB(path)
    r = db.reserve_contact(
        tenant="t",
        lender="l",
        borrower="b",
        channel="VOICE",
        at=T + timedelta(seconds=i),
        reservation_id=f"p{i}",
        budgets=[(T - timedelta(days=1), 2, 2)],
    )
    db.close()
    q.put(r.ok)


@pytest.mark.slow
def test_contact_budget_across_processes(tmp_path):
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    path = str(tmp_path / "p.db")
    SafetyDB(path).close()
    ps = [ctx.Process(target=_proc_reserve, args=(path, i, q)) for i in range(8)]
    for p in ps:
        p.start()
    for p in ps:
        p.join(timeout=120)
    results = [q.get(timeout=5) for _ in ps]
    assert sum(results) == 2
