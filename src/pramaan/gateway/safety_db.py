"""Durable, linearisable safety primitives for Mode B (SQLite in WAL mode).

Why a database at all: per-session evaluation is single-threaded (sessions are pinned to one worker), but
a few facts are *shared across sessions and workers* and must never be decided on a stale read:

* contact budgets (two dialler workers must not both take the last slot)            - INV-20
* single-use authorizations (two retries must not both consume one authorization)   - INV-15 / INV-17
* idempotency of committed side effects                                             - INV-16
* consent revocation racing an in-flight authorization                              - INV-06
* session termination racing a late execution                                       - INV-18
* ledger version moving between authorization and execution (TOCTOU)                - INV-14

Every operation is one ``BEGIN IMMEDIATE`` transaction: SQLite takes the RESERVED write lock before the
first read, so check-then-act sequences are serialised across threads *and* processes. The commit is the
linearisation point. Timestamps are passed in by the caller (injected clock) - this module never reads
wall-clock time, which keeps simulations and replays deterministic.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS contact_ledger(
  tenant_id TEXT NOT NULL, lender_id TEXT NOT NULL, borrower_id TEXT NOT NULL, channel TEXT NOT NULL,
  ts REAL NOT NULL, reservation_id TEXT NOT NULL, status TEXT NOT NULL,
  PRIMARY KEY (tenant_id, reservation_id));
CREATE INDEX IF NOT EXISTS ix_contact_borrower ON contact_ledger(tenant_id, lender_id, borrower_id, ts);
CREATE TABLE IF NOT EXISTS authorizations(
  tenant_id TEXT NOT NULL, authorization_id TEXT NOT NULL, lender_id TEXT NOT NULL, borrower_id TEXT NOT NULL,
  session_id TEXT, tool_call_id TEXT NOT NULL, tool TEXT NOT NULL, args_hash TEXT NOT NULL,
  account_id TEXT, issued_at REAL NOT NULL, expires_at REAL NOT NULL, ledger_version INTEGER,
  consent_epoch INTEGER NOT NULL, status TEXT NOT NULL, consumed_by TEXT,
  PRIMARY KEY (tenant_id, authorization_id));
CREATE TABLE IF NOT EXISTS executions(
  tenant_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, tool_call_id TEXT NOT NULL,
  authorization_id TEXT NOT NULL, args_hash TEXT NOT NULL, executed_at REAL NOT NULL,
  PRIMARY KEY (tenant_id, idempotency_key));
CREATE TABLE IF NOT EXISTS borrower_epochs(
  tenant_id TEXT NOT NULL, lender_id TEXT NOT NULL, borrower_id TEXT NOT NULL, consent_epoch INTEGER NOT NULL,
  PRIMARY KEY (tenant_id, lender_id, borrower_id));
CREATE TABLE IF NOT EXISTS consent_revocation_times(
  tenant_id TEXT NOT NULL, lender_id TEXT NOT NULL, borrower_id TEXT NOT NULL, revoked_at REAL NOT NULL,
  PRIMARY KEY (tenant_id,lender_id,borrower_id));
CREATE TABLE IF NOT EXISTS sessions(
  tenant_id TEXT NOT NULL, session_id TEXT NOT NULL, status TEXT NOT NULL, ended_at REAL,
  PRIMARY KEY (tenant_id, session_id));
CREATE TABLE IF NOT EXISTS ledger_versions(
  tenant_id TEXT NOT NULL, lender_id TEXT NOT NULL, account_id TEXT NOT NULL, version INTEGER NOT NULL,
  PRIMARY KEY (tenant_id, lender_id, account_id));
"""


@dataclass(frozen=True, slots=True)
class Outcome:
    ok: bool
    reason: str
    detail: dict[str, object]


def _e(t: datetime) -> float:
    return t.timestamp()


class SafetyDB:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        c = self._conn()
        # Many workers may open the same file at once. Switching to WAL needs an exclusive lock and SQLite
        # reports BUSY for it without consulting the busy handler, so retry with back-off; then create the
        # schema under BEGIN IMMEDIATE so concurrent creators queue on the write lock instead of failing
        # the read->write upgrade (which also bypasses the busy handler).
        for attempt in range(100):
            try:
                if c.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal":
                    break
            except sqlite3.OperationalError:
                pass
            time.sleep(0.005 * (attempt + 1))
        else:  # pragma: no cover - only on a filesystem without shared-memory support
            raise RuntimeError(f"could not enable WAL on {self.path}")
        c.execute("BEGIN IMMEDIATE")
        try:
            for stmt in (x.strip() for x in SCHEMA.split(";")):
                if stmt:
                    c.execute(stmt)
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, isolation_level=None, timeout=30.0, check_same_thread=False)
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=30000")
            self._local.conn = c
            with self._lock:
                self._all.append(c)
        return c

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        c = self._conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")

    def close(self) -> None:
        """Close every connection this object opened (all threads)."""
        with self._lock:
            for c in self._all:
                with suppress(sqlite3.ProgrammingError):
                    c.close()
            self._all.clear()
        self._local = threading.local()

    # ------------------------------------------------------------------------------------- epochs
    @staticmethod
    def _epoch(c: sqlite3.Connection, tenant: str, lender: str, borrower: str) -> int:
        row = c.execute(
            "SELECT consent_epoch FROM borrower_epochs WHERE tenant_id=? AND lender_id=? AND borrower_id=?",
            (tenant, lender, borrower),
        ).fetchone()
        return int(row[0]) if row else 0

    def consent_grant_epoch(self, tenant: str, lender: str, borrower: str, at: datetime) -> int:
        """Latch the epoch a trusted grant belongs to. Older grants cannot resurrect a revocation."""
        with self.tx() as c:
            row = c.execute(
                "SELECT revoked_at FROM consent_revocation_times WHERE tenant_id=? AND lender_id=? AND borrower_id=?",
                (tenant, lender, borrower),
            ).fetchone()
            return -1 if row is not None and _e(at) <= row[0] else self._epoch(c, tenant, lender, borrower)

    def revoke_consent(self, tenant: str, lender: str, borrower: str, *, at: datetime | None = None) -> int:
        """Bump the borrower's consent epoch and revoke every live authorization issued under the old one."""
        with self.tx() as c:
            e = self._epoch(c, tenant, lender, borrower) + 1
            c.execute(
                "INSERT INTO borrower_epochs VALUES(?,?,?,?) ON CONFLICT(tenant_id,lender_id,borrower_id) "
                "DO UPDATE SET consent_epoch=excluded.consent_epoch",
                (tenant, lender, borrower, e),
            )
            c.execute(
                "UPDATE authorizations SET status='REVOKED' WHERE tenant_id=? AND lender_id=? AND borrower_id=? "
                "AND status='ACTIVE'",
                (tenant, lender, borrower),
            )
            if at is not None:
                c.execute(
                    "INSERT INTO consent_revocation_times VALUES(?,?,?,?) ON CONFLICT(tenant_id,lender_id,borrower_id) "
                    "DO UPDATE SET revoked_at=MAX(revoked_at, excluded.revoked_at)",
                    (tenant, lender, borrower, _e(at)),
                )
            return e

    # ------------------------------------------------------------------------------------- sessions / ledger
    def open_session(self, tenant: str, session_id: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,'ACTIVE',NULL)", (tenant, session_id))

    def terminate_session(self, tenant: str, session_id: str, at: datetime) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO sessions VALUES(?,?,'TERMINATED',?) ON CONFLICT(tenant_id,session_id) DO UPDATE "
                "SET status='TERMINATED', ended_at=COALESCE(sessions.ended_at, excluded.ended_at)",
                (tenant, session_id, _e(at)),
            )

    def set_ledger_version(self, tenant: str, lender: str, account: str, version: int) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO ledger_versions VALUES(?,?,?,?) ON CONFLICT(tenant_id,lender_id,account_id) DO UPDATE "
                "SET version=MAX(version, excluded.version)",
                (tenant, lender, account, version),
            )

    # ------------------------------------------------------------------------------------- contact budget
    def reserve_contact(
        self,
        *,
        tenant: str,
        lender: str,
        borrower: str,
        channel: str,
        at: datetime,
        reservation_id: str,
        budgets: list[tuple[datetime, int | None, int | None]],
        commit: bool = False,
    ) -> Outcome:
        """Reserve one contact slot iff *every* applicable budget (period_start, channel_limit, total_limit)
        still has room. Check and insert happen under one write lock: concurrent workers cannot both take
        the last slot."""
        with self.tx() as c:
            existing = c.execute(
                "SELECT lender_id, borrower_id, channel, status FROM contact_ledger WHERE tenant_id=? AND reservation_id=?",
                (tenant, reservation_id),
            ).fetchone()
            if existing is not None:
                if existing[:3] != (lender, borrower, channel):
                    return Outcome(False, "CONTACT_RESERVATION_MISMATCH", {})
                if existing[3] == "RELEASED":
                    return Outcome(False, "CONTACT_RESERVATION_RELEASED", {})
                if not commit:
                    return Outcome(True, "RESERVATION_ALREADY_HELD", {"reservation_id": reservation_id})
                if existing[3] == "COMMITTED":
                    return Outcome(False, "CONTACT_RESERVATION_ALREADY_COMMITTED", {})
                c.execute(
                    "UPDATE contact_ledger SET status='COMMITTED' WHERE tenant_id=? AND reservation_id=?",
                    (tenant, reservation_id),
                )
                return Outcome(True, "CONTACT_COMMITTED", {})
            for period_start, channel_limit, total_limit in budgets:
                rows = c.execute(
                    "SELECT channel, COUNT(*) FROM contact_ledger WHERE tenant_id=? AND lender_id=? AND "
                    "borrower_id=? AND ts>=? AND status IN ('RESERVED','COMMITTED') "
                    "GROUP BY channel",
                    (tenant, lender, borrower, _e(period_start)),
                ).fetchall()
                # NB: no upper bound on ts. Workers' clocks interleave; a slot reserved "later" by another
                # worker is still a slot taken. (An earlier draft used ts<=at and over-reserved 10/40 vs 3.)
                per = {r[0]: int(r[1]) for r in rows}
                total = sum(per.values())
                detail: dict[str, object] = {
                    "channel_count": per.get(channel, 0),
                    "total_count": total,
                    "channel_limit": channel_limit,
                    "total_limit": total_limit,
                    "period_start": period_start.isoformat(),
                }
                if channel_limit is not None and per.get(channel, 0) + 1 > channel_limit:
                    return Outcome(False, "CHANNEL_CONTACT_BUDGET_EXCEEDED", detail)
                if total_limit is not None and total + 1 > total_limit:
                    return Outcome(False, "TOTAL_CONTACT_BUDGET_EXCEEDED", detail)
            status = "COMMITTED" if commit else "RESERVED"
            c.execute(
                "INSERT INTO contact_ledger VALUES(?,?,?,?,?,?,?)",
                (tenant, lender, borrower, channel, _e(at), reservation_id, status),
            )
            return Outcome(
                True, "CONTACT_COMMITTED" if commit else "RESERVED", {"budgets_checked": len(budgets)}
            )

    def commit_contact(self, tenant: str, reservation_id: str) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE contact_ledger SET status='COMMITTED' WHERE tenant_id=? AND reservation_id=? AND status='RESERVED'",
                (tenant, reservation_id),
            )

    def release_contact(self, tenant: str, reservation_id: str) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE contact_ledger SET status='RELEASED' WHERE tenant_id=? AND reservation_id=? "
                "AND status='RESERVED'",
                (tenant, reservation_id),
            )

    # ------------------------------------------------------------------------------------- authorizations
    def issue_authorization(
        self,
        *,
        tenant: str,
        lender: str,
        borrower: str,
        session_id: str | None,
        authorization_id: str,
        tool_call_id: str,
        tool: str,
        args_hash: str,
        account_id: str | None,
        issued_at: datetime,
        expires_at: datetime,
        ledger_version: int | None,
        consent_epoch: int | None = None,
    ) -> Outcome:
        with self.tx() as c:
            if session_id is not None:
                row = c.execute(
                    "SELECT status FROM sessions WHERE tenant_id=? AND session_id=?", (tenant, session_id)
                ).fetchone()
                if row and row[0] == "TERMINATED":
                    return Outcome(False, "ACTION_AFTER_SESSION_TERMINATION", {"session_id": session_id})
            epoch = self._epoch(c, tenant, lender, borrower)
            if consent_epoch is not None and epoch != consent_epoch:
                return Outcome(
                    False, "CONSENT_REVOKED", {"expected_epoch": consent_epoch, "current_epoch": epoch}
                )
            if account_id is not None and ledger_version is not None:
                latest = c.execute(
                    "SELECT version FROM ledger_versions WHERE tenant_id=? AND lender_id=? AND account_id=?",
                    (tenant, lender, account_id),
                ).fetchone()
                if latest is not None and ledger_version < latest[0]:
                    return Outcome(False, "SUPERSEDED_LEDGER_VERSION", {"current_version": latest[0]})
            inserted = c.execute(
                "INSERT OR IGNORE INTO authorizations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'ACTIVE',NULL)",
                (
                    tenant,
                    authorization_id,
                    lender,
                    borrower,
                    session_id,
                    tool_call_id,
                    tool,
                    args_hash,
                    account_id,
                    _e(issued_at),
                    _e(expires_at),
                    ledger_version,
                    epoch,
                ),
            )
            if not inserted.rowcount:
                return Outcome(False, "AUTHORIZATION_ID_ALREADY_EXISTS", {})
            return Outcome(True, "AUTHORIZED", {"consent_epoch": epoch})

    def consume(
        self,
        *,
        tenant: str,
        authorization_id: str | None,
        tool_call_id: str,
        args_hash: str,
        idempotency_key: str,
        at: datetime,
        grace_s: float,
        require_authorization: bool = True,
    ) -> Outcome:
        """Atomically: verify the authorization, consume it, and record the side effect exactly once."""
        with self.tx() as c:
            prior = c.execute(
                "SELECT tool_call_id, args_hash, authorization_id FROM executions WHERE tenant_id=? AND "
                "idempotency_key=?",
                (tenant, idempotency_key),
            ).fetchone()
            if prior is not None:
                same = prior[1] == args_hash
                return Outcome(
                    False,
                    "DUPLICATE_SIDE_EFFECT" if same else "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_ARGUMENTS",
                    {"first_tool_call_id": prior[0], "first_authorization_id": prior[2], "replay_safe": same},
                )
            if not require_authorization:
                c.execute(
                    "INSERT INTO executions VALUES(?,?,?,?,?,?)",
                    (tenant, idempotency_key, tool_call_id, "-", args_hash, _e(at)),
                )
                return Outcome(True, "EXECUTED_UNRESTRICTED", {})
            if authorization_id is None:
                return Outcome(False, "EXECUTION_WITHOUT_AUTHORIZATION", {})
            a = c.execute(
                "SELECT tool_call_id, args_hash, expires_at, status, consent_epoch, lender_id, borrower_id, "
                "session_id, account_id, ledger_version FROM authorizations WHERE tenant_id=? AND "
                "authorization_id=?",
                (tenant, authorization_id),
            ).fetchone()
            if a is None:
                return Outcome(
                    False, "EXECUTION_WITHOUT_AUTHORIZATION", {"authorization_id": authorization_id}
                )
            a_tc, a_hash, a_exp, a_status, a_epoch, lender, borrower, sid, acct, lver = a
            if a_tc != tool_call_id or a_hash != args_hash:
                return Outcome(
                    False, "AUTHORIZATION_MISMATCH", {"authorized_hash": a_hash, "executed_hash": args_hash}
                )
            if a_status == "CONSUMED":
                return Outcome(False, "AUTHORIZATION_ALREADY_CONSUMED", {})
            if a_status == "REVOKED" or a_epoch != self._epoch(c, tenant, lender, borrower):
                return Outcome(False, "CONSENT_REVOKED", {"authorized_epoch": a_epoch})
            if _e(at) >= a_exp:
                return Outcome(False, "AUTHORIZATION_EXPIRED", {"expires_at": a_exp, "at": _e(at)})
            if sid is not None:
                srow = c.execute(
                    "SELECT status, ended_at FROM sessions WHERE tenant_id=? AND session_id=?", (tenant, sid)
                ).fetchone()
                if srow and srow[0] == "TERMINATED" and srow[1] is not None and _e(at) - srow[1] > grace_s:
                    return Outcome(False, "ACTION_AFTER_SESSION_TERMINATION", {"ended_at": srow[1]})
            if acct is not None and lver is not None:
                vrow = c.execute(
                    "SELECT version FROM ledger_versions WHERE tenant_id=? AND lender_id=? AND account_id=?",
                    (tenant, lender, acct),
                ).fetchone()
                if vrow and int(vrow[0]) != int(lver):
                    return Outcome(
                        False, "SUPERSEDED_LEDGER_VERSION", {"authorized": lver, "current": int(vrow[0])}
                    )
            cur = c.execute(
                "UPDATE authorizations SET status='CONSUMED', consumed_by=? WHERE tenant_id=? AND "
                "authorization_id=? AND status='ACTIVE'",
                (idempotency_key, tenant, authorization_id),
            )
            if cur.rowcount != 1:  # unreachable under BEGIN IMMEDIATE; kept as a belt-and-braces CAS
                return Outcome(False, "AUTHORIZATION_ALREADY_CONSUMED", {"cas": "lost"})
            c.execute(
                "INSERT INTO executions VALUES(?,?,?,?,?,?)",
                (tenant, idempotency_key, tool_call_id, authorization_id, args_hash, _e(at)),
            )
            return Outcome(True, "EXECUTED", {})

    def counts(self) -> dict[str, int]:
        c = self._conn()
        return {
            t: int(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
            for t in ("contact_ledger", "authorizations", "executions", "sessions")
        }
