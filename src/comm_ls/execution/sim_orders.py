"""Account-isolated local order lifecycle laboratory. NO IB order adapter.

Broker state and intent journal persist in separate tables to exercise the
send/ack crash boundary. Fills occur only when explicitly injected by a test;
there is no claim of realistic paper-market fills or live trading readiness.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .planner import MANUAL_ONLY_INSTRUMENTS, number, shares, utc, validate_quantity

SIM_ACCOUNTS = {"crypto": "SIM_CRYPTO", "main": "SIM_MAIN"}


@dataclass(frozen=True)
class LimitIntent:
    intent_id: str
    symbol: str
    action: str
    quantity: int
    limit_price: str
    expires_at: str
    account: str = "SIM_CRYPTO"
    book: str = "crypto"
    order_type: str = "LMT"
    tif: str = "DAY"
    outside_rth: bool = False

    @property
    def digest(self):
        return hashlib.sha256(
            json.dumps(asdict(self), sort_keys=True).encode()
        ).hexdigest()

    def validate(self, now: datetime):
        if now.tzinfo is None or utc(self.expires_at) <= now:
            raise ValueError("Intent expired or clock lacks timezone")
        if SIM_ACCOUNTS.get(self.book) != self.account:
            raise ValueError(
                "Local simulator requires matching SIM_CRYPTO/SIM_MAIN scope; no IB account"
            )
        if not self.intent_id or not self.symbol or self.symbol != self.symbol.upper():
            raise ValueError("Invalid intent identity")
        if self.symbol in MANUAL_ONLY_INSTRUMENTS:
            raise ValueError("Manual-only instrument")
        if self.order_type != "LMT" or self.tif != "DAY" or self.outside_rth:
            raise ValueError("Only regular-hours DAY LIMIT intents supported")
        if (
            type(self.quantity) is not int
            or shares(self.quantity) <= 0
            or self.action not in {"BUY", "SELL"}
        ):
            raise ValueError("Invalid quantity/action")
        if number(self.limit_price) <= 0:
            raise ValueError("Invalid limit")


class SimulatedBroker:
    """Durable local fake, not IB paper; never connects to a network."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS sim_remote (
            ref TEXT PRIMARY KEY, payload TEXT NOT NULL, filled INTEGER NOT NULL,
            status TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS sim_remote_execs (
            exec_id TEXT PRIMARY KEY, ref TEXT NOT NULL, quantity INTEGER NOT NULL,
            price TEXT NOT NULL)""")
        self.db.commit()
        self.submit_calls = 0
        self.lose_next_ack = False
        self.fill_on_cancel = False
        self.lose_next_cancel_ack = False

    def close(self):
        self.db.close()

    def submit(self, intent: LimitIntent):
        # Even this fake cannot be passed a real account or non-limit order.
        if (
            SIM_ACCOUNTS.get(intent.book) != intent.account
            or intent.order_type != "LMT"
        ):
            raise ValueError("Simulator scope violation")
        self.submit_calls += 1
        with self.db:
            self.db.execute(
                "INSERT INTO sim_remote VALUES (?,?,0,'ACKNOWLEDGED')",
                (intent.intent_id, json.dumps(asdict(intent), sort_keys=True)),
            )
        if self.lose_next_ack:
            self.lose_next_ack = False
            raise TimeoutError("Injected: accepted remotely, acknowledgement lost")
        return self.lookup(intent.intent_id)

    def lookup(self, ref: str):
        row = self.db.execute(
            "SELECT payload,filled,status FROM sim_remote WHERE ref=?", (ref,)
        ).fetchone()
        if row is None:
            return None
        return dict(
            intent=json.loads(row[0]),
            filled=row[1],
            status=row[2],
            executions=[
                dict(exec_id=e[0], quantity=e[1], price=e[2])
                for e in self.db.execute(
                    "SELECT exec_id,quantity,price FROM sim_remote_execs WHERE ref=?",
                    (ref,),
                )
            ],
        )

    def fill(self, ref: str, exec_id: str, quantity: int, price: str):
        row = self.lookup(ref)
        if row is None:
            raise ValueError("Unknown simulated order")
        existing = self.db.execute(
            "SELECT ref,quantity,price FROM sim_remote_execs WHERE exec_id=?",
            (exec_id,),
        ).fetchone()
        if existing:
            if existing != (ref, quantity, price):
                raise ValueError("Conflicting execution ID")
            return
        total = row["intent"]["quantity"]
        if shares(quantity) <= 0 or row["filled"] + quantity > total:
            raise ValueError("Invalid simulated fill size")
        if row["status"] not in {"ACKNOWLEDGED", "PARTIALLY_FILLED"}:
            raise ValueError("Order not working")
        limit = number(row["intent"]["limit_price"])
        px = number(price)
        if (
            px <= 0
            or (row["intent"]["action"] == "BUY" and px > limit)
            or (row["intent"]["action"] == "SELL" and px < limit)
        ):
            raise ValueError("Fill violates limit")
        filled = row["filled"] + quantity
        with self.db:
            self.db.execute(
                "INSERT INTO sim_remote_execs VALUES (?,?,?,?)",
                (exec_id, ref, quantity, price),
            )
            self.db.execute(
                "UPDATE sim_remote SET filled=?,status=? WHERE ref=?",
                (filled, "FILLED" if filled == total else "PARTIALLY_FILLED", ref),
            )

    def cancel(self, ref: str):
        row = self.lookup(ref)
        if row is None:
            raise ValueError("Unknown simulated order")
        if self.fill_on_cancel and row["status"] in {
            "ACKNOWLEDGED",
            "PARTIALLY_FILLED",
        }:
            self.fill_on_cancel = False
            self.fill(
                ref,
                ref + ":race",
                row["intent"]["quantity"] - row["filled"],
                row["intent"]["limit_price"],
            )
        with self.db:
            self.db.execute(
                "UPDATE sim_remote SET status='CANCELLED' WHERE ref=? AND status IN ('ACKNOWLEDGED','PARTIALLY_FILLED')",
                (ref,),
            )
        if self.lose_next_cancel_ack:
            self.lose_next_cancel_ack = False
            raise TimeoutError("Injected: cancellation accepted, acknowledgement lost")
        return self.lookup(ref)


class SimOrderEngine:
    """Offline crash/retry discipline. No generic/live broker can be injected."""

    def __init__(self, path: Path, broker: SimulatedBroker):
        if type(broker) is not SimulatedBroker:
            raise ValueError("Only the local simulated broker is supported")
        self.broker = broker
        self.db = sqlite3.connect(path, timeout=5)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sim_intents (
                id TEXT PRIMARY KEY, symbol TEXT NOT NULL, digest TEXT NOT NULL,
                payload TEXT NOT NULL, state TEXT NOT NULL, filled INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sim_events (
                id INTEGER PRIMARY KEY, intent_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sim_controls (id INTEGER PRIMARY KEY CHECK(id=1), paused INTEGER NOT NULL);
            INSERT OR IGNORE INTO sim_controls VALUES (1,1);
            CREATE TABLE IF NOT EXISTS sim_account_controls (
                account TEXT PRIMARY KEY, paused INTEGER NOT NULL);
        """)
        self.db.commit()
        # Preserve the existing Crypto-only lab's orders, events and pause state.
        try:
            self.db.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(sim_intents)")}
            if "account" not in columns:
                self.db.execute(
                    "ALTER TABLE sim_intents ADD COLUMN account TEXT NOT NULL DEFAULT 'SIM_CRYPTO'"
                )
            self.db.execute("DROP INDEX IF EXISTS sim_one_active_symbol")
            self.db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS sim_one_active_account_symbol ON sim_intents(account,symbol) WHERE state NOT IN ('FILLED','CANCELLED','REJECTED')"
            )
            old_pause = self.db.execute(
                "SELECT paused FROM sim_controls WHERE id=1"
            ).fetchone()[0]
            for account in SIM_ACCOUNTS.values():
                self.db.execute(
                    "INSERT OR IGNORE INTO sim_account_controls VALUES (?,?)",
                    (account, old_pause if account == "SIM_CRYPTO" else 1),
                )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def close(self):
        self.db.close()

    def pause(self, value=True, *, book="crypto"):
        if book not in SIM_ACCOUNTS:
            raise ValueError("Unknown simulation book")
        with self.db:
            self.db.execute(
                "UPDATE sim_account_controls SET paused=? WHERE account=?",
                (int(value), SIM_ACCOUNTS[book]),
            )

    def _event(self, ref, kind, payload):
        self.db.execute(
            "INSERT INTO sim_events(intent_id,kind,payload) VALUES (?,?,?)",
            (ref, kind, json.dumps(payload, sort_keys=True)),
        )

    def approve(
        self,
        intent: LimitIntent,
        *,
        now: datetime,
        confirmation: str,
        large_order_confirmed=False,
    ):
        intent.validate(now)
        if confirmation != intent.digest:
            raise ValueError("Approval must match exact immutable intent hash")
        notional = number(intent.limit_price) * intent.quantity
        if notional > 1000 and not large_order_confirmed:
            raise ValueError("Above USD1000 requires explicit additional confirmation")
        with self.db:
            self.db.execute(
                "INSERT INTO sim_intents(id,symbol,digest,payload,state,account) VALUES (?,?,?,?,'APPROVED',?)",
                (
                    intent.intent_id,
                    intent.symbol,
                    intent.digest,
                    json.dumps(asdict(intent), sort_keys=True),
                    intent.account,
                ),
            )
            self._event(
                intent.intent_id,
                "approved_local_simulation",
                dict(
                    digest=intent.digest,
                    notional_usd=str(notional),
                    warning=notional > 500,
                    large_order_confirmed=large_order_confirmed,
                ),
            )

    def get(self, ref):
        row = self.db.execute(
            "SELECT payload,state,filled FROM sim_intents WHERE id=?", (ref,)
        ).fetchone()
        if row is None:
            raise ValueError("Unknown intent")
        return dict(
            intent=LimitIntent(**json.loads(row[0])), state=row[1], filled=row[2]
        )

    def submit(
        self, ref: str, *, now: datetime, action: str, quantity, limit_price: str
    ):
        row = self.get(ref)
        intent = row["intent"]
        intent.validate(now)
        validate_quantity(
            intent.quantity if intent.action == "BUY" else -intent.quantity,
            action=action,
            quantity=quantity,
        )
        if number(limit_price) != number(intent.limit_price):
            raise ValueError(
                "Price changed; cancel/review a new intent, never silently reprice"
            )
        # Reserve durably BEFORE crossing the simulated broker boundary. Repeated
        # send or a second process cannot reuse this APPROVED state.
        try:
            self.db.execute("BEGIN IMMEDIATE")
            if self.db.execute(
                "SELECT paused FROM sim_account_controls WHERE account=?",
                (intent.account,),
            ).fetchone()[0]:
                raise ValueError("Simulation paused")
            updated = self.db.execute(
                "UPDATE sim_intents SET state='SEND_PENDING' WHERE id=? AND state='APPROVED'",
                (ref,),
            )
            if updated.rowcount != 1:
                raise ValueError("Already attempted; reconcile, DO NOT resend")
            self._event(ref, "send_pending", dict(digest=intent.digest))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        try:
            self.broker.submit(intent)
        except Exception:
            with self.db:
                self.db.execute(
                    "UPDATE sim_intents SET state='UNKNOWN' WHERE id=?", (ref,)
                )
                self._event(ref, "send_outcome_unknown", {})
            raise
        return self.reconcile(ref)

    def withdraw(self, ref: str):
        """Withdraw a never-sent approval only; not a substitute for broker cancel."""
        with self.db:
            updated = self.db.execute(
                "UPDATE sim_intents SET state='REJECTED' WHERE id=? AND state='APPROVED'",
                (ref,),
            )
            if updated.rowcount != 1:
                raise ValueError(
                    "Cannot withdraw an attempted order; broker reconciliation required"
                )
            self._event(ref, "unsent_approval_withdrawn", {})

    def reconcile(self, ref: str):
        row = self.get(ref)
        remote = self.broker.lookup(ref)
        if remote is None:
            return row  # absence is not proof of a failed submit
        if remote["intent"] != asdict(row["intent"]):
            raise ValueError(
                "Broker order changed manually; explicit reconciliation required"
            )
        status = remote["status"]
        if status not in {"ACKNOWLEDGED", "PARTIALLY_FILLED", "FILLED", "CANCELLED"}:
            raise ValueError("Unrecognized broker state")
        filled = shares(remote["filled"])
        if not row["filled"] <= filled <= row["intent"].quantity:
            raise ValueError("Fill regression/overfill requires manual review")
        if sum(e["quantity"] for e in remote["executions"]) != filled:
            raise ValueError("Execution total inconsistent")
        if status == "FILLED" and filled != row["intent"].quantity:
            raise ValueError("Invalid filled state")
        if status == "ACKNOWLEDGED" and filled != 0:
            raise ValueError("Acknowledged state with fills is inconsistent")
        if status == "PARTIALLY_FILLED" and not 0 < filled < row["intent"].quantity:
            raise ValueError("Invalid partial-fill state")
        if (
            row["state"] in {"FILLED", "CANCELLED", "REJECTED"}
            and status != row["state"]
        ):
            raise ValueError("Terminal state changed; manual reconciliation required")
        with self.db:
            self.db.execute(
                "UPDATE sim_intents SET state=?,filled=? WHERE id=?",
                (status, filled, ref),
            )
            self._event(ref, "broker_observation", remote)
        return self.get(ref)

    def cancel(self, ref: str):
        # Cancellation may reduce risk while paused, never creates a new order.
        row = self.reconcile(ref)
        if row["state"] in {"FILLED", "CANCELLED", "REJECTED"}:
            return row
        if row["state"] not in {"ACKNOWLEDGED", "PARTIALLY_FILLED", "CANCEL_PENDING"}:
            raise ValueError("Unknown submit outcome; reconcile before cancellation")
        with self.db:
            self.db.execute(
                "UPDATE sim_intents SET state='CANCEL_PENDING' WHERE id=?", (ref,)
            )
            self._event(ref, "cancel_requested", {})
        self.broker.cancel(ref)
        return self.reconcile(ref)  # cancellation request is not confirmation


def run_scenarios(path: Path, *, book: str = "crypto") -> list[dict]:
    """Bounded CLI demo, synthetic fills only, never uses IB credentials/socket."""
    from datetime import timedelta, timezone
    from uuid import uuid4

    if book not in SIM_ACCOUNTS:
        raise ValueError("Unknown simulation book")
    account = SIM_ACCOUNTS[book]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    broker = SimulatedBroker(path)
    engine = SimOrderEngine(path, broker)
    results = []
    engine.pause(False, book=book)  # simulation only; no real preview pause change
    try:
        for scenario in [
            "submit_cancel",
            "partial_cancel",
            "cancel_fill_race",
            "lost_ack_restart",
            "quantity_mismatch",
        ]:
            now = datetime.now(timezone.utc)
            intent = LimitIntent(
                uuid4().hex,
                "BHP" if book == "main" else "COIN",
                "BUY",
                2,
                "100.00",
                (now + timedelta(minutes=5)).isoformat(),
                book=book,
                account=account,
            )
            engine.approve(intent, now=now, confirmation=intent.digest)
            if scenario == "quantity_mismatch":
                before = broker.submit_calls
                try:
                    engine.submit(
                        intent.intent_id,
                        now=now,
                        action="BUY",
                        quantity=100,
                        limit_price="100.00",
                    )
                except ValueError:
                    assert broker.submit_calls == before
                else:
                    raise AssertionError("Quantity mismatch was not blocked")
                engine.withdraw(intent.intent_id)
            else:
                if scenario == "lost_ack_restart":
                    broker.lose_next_ack = True
                try:
                    engine.submit(
                        intent.intent_id,
                        now=now,
                        action="BUY",
                        quantity=2,
                        limit_price="100.00",
                    )
                except TimeoutError:
                    if scenario != "lost_ack_restart":
                        raise
                    engine.close()
                    broker.close()
                    broker = SimulatedBroker(path)
                    engine = SimOrderEngine(path, broker)
                    engine.reconcile(intent.intent_id)
                    assert broker.submit_calls == 0
                if scenario == "partial_cancel":
                    broker.fill(
                        intent.intent_id, intent.intent_id + ":fill", 1, "99.90"
                    )
                    engine.reconcile(intent.intent_id)
                if scenario == "cancel_fill_race":
                    broker.fill_on_cancel = True
                engine.cancel(intent.intent_id)
            row = engine.get(intent.intent_id)
            results.append(
                dict(
                    scenario=scenario,
                    intent_id=intent.intent_id,
                    state=row["state"],
                    filled=row["filled"],
                    account=account,
                )
            )
        return results
    finally:
        engine.pause(True, book=book)
        engine.close()
        broker.close()
