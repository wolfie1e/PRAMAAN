"""Durable contact and authorization behavior across worker boundaries."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from pramaan.gateway import SafetyDB
from tests.conftest import T0


def test_one_contact_commit_per_reservation_across_workers(tmp_path):
    path = tmp_path / "contact.db"
    db = SafetyDB(path)
    params = {
        "tenant": "t",
        "lender": "l",
        "borrower": "b",
        "channel": "VOICE",
        "at": T0,
        "reservation_id": "R1",
        "budgets": [(T0 - timedelta(hours=1), 1, 1)],
    }
    try:
        assert db.reserve_contact(**params).ok
        assert (
            db.reserve_contact(**{**params, "borrower": "another"}).reason == "CONTACT_RESERVATION_MISMATCH"
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: db.reserve_contact(**params, commit=True), range(8)))
        assert sum(r.ok for r in outcomes) == 1
        assert {r.reason for r in outcomes if not r.ok} == {"CONTACT_RESERVATION_ALREADY_COMMITTED"}
    finally:
        db.close()


def test_retried_authorization_is_refused_after_reopening_the_store(tmp_path):
    path = tmp_path / "authorization.db"
    params = {
        "tenant": "t",
        "lender": "l",
        "borrower": "b",
        "session_id": "S",
        "authorization_id": "A",
        "tool_call_id": "TOOL",
        "tool": "send_payment_link",
        "args_hash": "h",
        "account_id": "AC",
        "issued_at": T0,
        "expires_at": T0 + timedelta(minutes=2),
        "ledger_version": 1,
    }
    worker = SafetyDB(path)
    try:
        worker.open_session("t", "S")
        assert worker.issue_authorization(**params).ok
    finally:
        worker.close()
    restarted = SafetyDB(path)
    try:
        outcome = restarted.issue_authorization(**params)
        assert not outcome.ok and outcome.reason == "AUTHORIZATION_ID_ALREADY_EXISTS"
        assert restarted.counts()["authorizations"] == 1
    finally:
        restarted.close()
