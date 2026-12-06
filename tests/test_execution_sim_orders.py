import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from comm_ls.execution.sim_orders import (
    LimitIntent,
    SimOrderEngine,
    SimulatedBroker,
    run_scenarios,
)


NOW = datetime(2026, 11, 18, 15, tzinfo=timezone.utc)


def intent(ref="one", **kwargs):
    return replace(
        LimitIntent(
            ref, "COIN", "BUY", 2, "100.00", (NOW + timedelta(minutes=5)).isoformat()
        ),
        **kwargs,
    )


@pytest.fixture
def lab(tmp_path):
    path = tmp_path / "sim.sqlite3"
    broker = SimulatedBroker(path)
    engine = SimOrderEngine(path, broker)
    yield engine, broker, path
    engine.close()
    broker.close()


def approve(engine, i, **kwargs):
    engine.approve(i, now=NOW, confirmation=i.digest, **kwargs)


def submit(engine, i, **kwargs):
    args = dict(
        now=NOW, action=i.action, quantity=i.quantity, limit_price=i.limit_price
    )
    args.update(kwargs)
    return engine.submit(i.intent_id, **args)


def test_paused_default_and_only_limit_crypto_scope(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    with pytest.raises(ValueError, match="paused"):
        submit(e, i)
    assert b.submit_calls == 0
    for changes in [
        dict(book="main"),
        dict(account="U21101183"),
        dict(account="DU123"),
        dict(order_type="MKT"),
        dict(outside_rth=True),
        dict(tif="GTC"),
        dict(quantity=1.5),
        dict(limit_price="NaN"),
        dict(symbol="FSUGY"),
    ]:
        with pytest.raises(ValueError):
            approve(e, intent("bad", **changes))


def test_approval_is_quantity_price_and_expiry_bound(lab):
    e, b, _ = lab
    i = intent()
    with pytest.raises(ValueError):
        e.approve(i, now=NOW, confirmation="wrong-hash")
    approve(e, i)
    e.pause(False)
    for changes in [
        dict(quantity=100),
        dict(action="SELL"),
        dict(limit_price="101"),
        dict(now=NOW + timedelta(hours=1)),
    ]:
        with pytest.raises(ValueError):
            submit(e, i, **changes)
    assert b.submit_calls == 0


def test_above1000_requires_additional_confirmation(lab):
    e, _, _ = lab
    i = intent(quantity=11)
    with pytest.raises(ValueError, match="1000"):
        approve(e, i)
    approve(e, i, large_order_confirmed=True)


def test_submit_partial_fill_cancel_and_dedup(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    assert submit(e, i)["state"] == "ACKNOWLEDGED"
    b.fill(i.intent_id, "exec1", 1, "99.99")
    b.fill(i.intent_id, "exec1", 1, "99.99")
    row = e.reconcile(i.intent_id)
    assert row["state"] == "PARTIALLY_FILLED" and row["filled"] == 1
    e.pause()
    row = e.cancel(i.intent_id)  # cancellation allowed during pause
    assert row["state"] == "CANCELLED" and row["filled"] == 1
    assert e.cancel(i.intent_id)["state"] == "CANCELLED"
    with pytest.raises(ValueError):
        submit(e, i)
    assert b.submit_calls == 1


def test_fill_during_cancel_does_not_claim_cancelled(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    submit(e, i)
    b.fill_on_cancel = True
    row = e.cancel(i.intent_id)
    assert row["state"] == "FILLED" and row["filled"] == 2


def test_lost_ack_restart_reconciles_without_resend(lab):
    e, b, path = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    b.lose_next_ack = True
    with pytest.raises(TimeoutError):
        submit(e, i)
    assert e.get(i.intent_id)["state"] == "UNKNOWN"
    second_b = SimulatedBroker(path)
    second = SimOrderEngine(path, second_b)
    try:
        assert second.reconcile(i.intent_id)["state"] == "ACKNOWLEDGED"
        with pytest.raises(ValueError):
            submit(second, i)
        assert second_b.submit_calls == 0
        assert second.cancel(i.intent_id)["state"] == "CANCELLED"
    finally:
        second.close()
        second_b.close()


def test_concurrent_intent_and_second_submit_blocked(lab):
    e, b, path = lab
    i = intent()
    approve(e, i)
    with pytest.raises(sqlite3.IntegrityError):
        approve(e, intent("other"))
    e.pause(False)
    other = SimOrderEngine(path, b)
    try:
        submit(e, i)
        with pytest.raises(ValueError):
            submit(other, i)
        assert b.submit_calls == 1
    finally:
        other.close()


def test_manual_price_change_not_automatically_overwritten(lab):
    import json

    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    submit(e, i)
    payload = b.lookup(i.intent_id)["intent"]
    payload["limit_price"] = "99.00"
    with b.db:
        b.db.execute(
            "UPDATE sim_remote SET payload=? WHERE ref=?",
            (json.dumps(payload), i.intent_id),
        )
    with pytest.raises(ValueError, match="changed manually"):
        e.reconcile(i.intent_id)
    with pytest.raises(ValueError):
        e.cancel(i.intent_id)
    assert b.lookup(i.intent_id)["intent"]["limit_price"] == "99.00"


def test_simulated_fill_must_respect_limit_and_remaining(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    submit(e, i)
    with pytest.raises(ValueError):
        b.fill(i.intent_id, "bad", 1, "101")
    with pytest.raises(ValueError):
        b.fill(i.intent_id, "bad", 3, "100")


def test_cli_scenarios_repeat_without_network_or_active_orders(tmp_path):
    path = tmp_path / "sim.sqlite3"
    for _ in range(2):
        result = run_scenarios(path)
        assert [r["state"] for r in result] == [
            "CANCELLED",
            "CANCELLED",
            "FILLED",
            "CANCELLED",
            "REJECTED",
        ]
        assert {r["account"] for r in result} == {"SIM_CRYPTO"}
    db = sqlite3.connect(path)
    assert (
        db.execute(
            "SELECT paused FROM sim_account_controls WHERE account='SIM_CRYPTO'"
        ).fetchone()[0]
        == 1
    )
    db.close()


def test_cancel_ack_loss_recovered_without_resubmission(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    submit(e, i)
    b.lose_next_cancel_ack = True
    with pytest.raises(TimeoutError):
        e.cancel(i.intent_id)
    assert e.get(i.intent_id)["state"] == "CANCEL_PENDING"
    assert e.reconcile(i.intent_id)["state"] == "CANCELLED"
    assert b.submit_calls == 1


def test_crash_after_reservation_without_known_remote_order_never_resends(lab):
    e, b, _ = lab
    i = intent()
    approve(e, i)
    e.pause(False)
    with e.db:
        e.db.execute(
            "UPDATE sim_intents SET state='SEND_PENDING' WHERE id=?", (i.intent_id,)
        )
    assert e.reconcile(i.intent_id)["state"] == "SEND_PENDING"
    with pytest.raises(ValueError):
        submit(e, i)
    with pytest.raises(ValueError):
        e.cancel(i.intent_id)
    with pytest.raises(ValueError):
        e.withdraw(i.intent_id)
    assert b.submit_calls == 0


def test_main_scenarios_have_separate_account_and_no_ib(tmp_path):
    path = tmp_path / "sim.sqlite3"
    for book in ["main", "crypto", "main"]:
        result = run_scenarios(path, book=book)
        assert {r["account"] for r in result} == {
            "SIM_MAIN" if book == "main" else "SIM_CRYPTO"
        }
        assert [r["state"] for r in result] == [
            "CANCELLED",
            "CANCELLED",
            "FILLED",
            "CANCELLED",
            "REJECTED",
        ]


def test_same_symbol_allowed_across_accounts_but_pause_is_independent(lab):
    e, b, _ = lab
    crypto = intent("crypto")
    main = intent("main", book="main", account="SIM_MAIN")
    approve(e, crypto)
    approve(e, main)
    e.pause(False)  # Crypto only
    assert submit(e, crypto)["state"] == "ACKNOWLEDGED"
    with pytest.raises(ValueError, match="paused"):
        submit(e, main)
    e.pause(False, book="main")
    assert submit(e, main)["state"] == "ACKNOWLEDGED"
    assert b.submit_calls == 2
    e.cancel("main")
    assert e.get("crypto")["state"] == "ACKNOWLEDGED"


def test_existing_crypto_journal_migration_preserves_history(tmp_path):
    import json
    from dataclasses import asdict

    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript("""
      CREATE TABLE sim_intents(id TEXT PRIMARY KEY, symbol TEXT NOT NULL,
        digest TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
        filled INTEGER NOT NULL DEFAULT 0);
      CREATE UNIQUE INDEX sim_one_active_symbol ON sim_intents(symbol)
        WHERE state NOT IN ('FILLED','CANCELLED','REJECTED');
      CREATE TABLE sim_controls(id INTEGER PRIMARY KEY, paused INTEGER NOT NULL);
      INSERT INTO sim_controls VALUES(1,0);
    """)
    i = intent()
    old.execute(
        "INSERT INTO sim_intents VALUES(?,?,?,?,?,?)",
        (i.intent_id, i.symbol, i.digest, json.dumps(asdict(i)), "APPROVED", 0),
    )
    old.commit()
    old.close()
    broker = SimulatedBroker(path)
    engine = SimOrderEngine(path, broker)
    try:
        assert engine.get(i.intent_id)["state"] == "APPROVED"
        assert dict(
            engine.db.execute("SELECT account,paused FROM sim_account_controls")
        ) == {"SIM_CRYPTO": 0, "SIM_MAIN": 1}
        main = intent("main", book="main", account="SIM_MAIN")
        approve(engine, main)  # same symbol, different account
        assert engine.db.execute("SELECT COUNT(*) FROM sim_intents").fetchone()[0] == 2
    finally:
        engine.close()
        broker.close()
