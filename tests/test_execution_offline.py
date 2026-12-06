import csv
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from comm_ls.execution.journal import Journal
from comm_ls.execution.planner import (
    Intent,
    Package,
    load_package,
    plan,
    validate_quantity,
)


NOW = datetime(2026, 11, 18, 15, tzinfo=timezone.utc)


def package(*intents):
    return Package("main", "U20528890", "2026-11-18", "digest", tuple(intents))


def intent(symbol="BHP", opening=0, desired=2, kind="stock"):
    return Intent(symbol, kind, opening, desired, desired - opening, Decimal("100"))


def snapshot(p, price="100"):
    return dict(
        account=p.account,
        session_date=p.day,
        as_of=NOW.isoformat(),
        complete=True,
        session_open=True,
        positions={i.symbol: i.opening for i in p.intents},
        open_orders=[],
        quotes={
            i.symbol: dict(
                bid=price, ask=price, data_type="live", as_of=NOW.isoformat()
            )
            for i in p.intents
        },
    )


def test_one_share_cannot_become_one_hundred():
    validate_quantity(1, action="BUY", quantity=1)
    for q in [100, -1, 0, float("nan"), 1.5]:
        with pytest.raises(ValueError):
            validate_quantity(1, action="BUY", quantity=q)
    with pytest.raises(ValueError):
        validate_quantity(1, action="SELL", quantity=1)


@pytest.mark.parametrize(
    "price,qty,status,warn",
    [
        ("49", 2, "SKIP_SMALL_REBALANCE", False),
        ("50", 2, "PREVIEW_ONLY", False),
        ("250", 2, "PREVIEW_ONLY", False),
        ("251", 2, "PREVIEW_ONLY", True),
        ("500", 2, "PREVIEW_ONLY", True),
        ("501", 2, "REQUIRES_HUMAN_CONFIRMATION", True),
    ],
)
def test_notional_boundaries(price, qty, status, warn):
    p = package(intent(desired=qty))
    row = plan(p, snapshot(p, price), now=NOW)[0]
    assert row["status"] == status
    assert row["warning"] == warn


@pytest.mark.parametrize(
    "reason",
    ["liquidation", "risk_reduction", "corporate_event_exit", "error_correction"],
)
def test_small_exit_exempt_but_not_quantity_controls(reason):
    p = package(intent(opening=10, desired=9))
    assert plan(p, snapshot(p, "20"), now=NOW)[0]["status"] == "SKIP_SMALL_REBALANCE"
    assert (
        plan(p, snapshot(p, "20"), now=NOW, exceptions={"BHP": reason})[0]["status"]
        == "PREVIEW_ONLY"
    )


@pytest.mark.parametrize(
    "opening,desired,current,price,status,exempt",
    [
        (-198, -238, -198, "1.42", "PREVIEW_ONLY", True),
        (20, 23, 20, "10", "PREVIEW_ONLY", True),
        (20, 22, 20, "10", "SKIP_SMALL_REBALANCE", False),
        (0, 3, 0, "10", "SKIP_SMALL_REBALANCE", False),
        (20, 23, 21, "10", "SKIP_SMALL_REBALANCE", False),
        (20, 100, 85, "1", "PREVIEW_ONLY", True),
        (0, 100, 85, "12", "REQUIRES_HUMAN_CONFIRMATION", False),
        (0, 100, 85, "6", "PREVIEW_ONLY", True),
    ],
)
def test_position_percentage_floor(opening, desired, current, price, status, exempt):
    p = package(intent(opening=opening, desired=desired))
    s = snapshot(p, price)
    s["positions"]["BHP"] = current
    row = plan(p, s, now=NOW)[0]
    assert row["status"] == status
    assert (row["exemption"] == "rebalance_ge_15pct") is exempt


def test_large_position_percentage_still_blocks_stale_quote():
    p = package(intent(opening=-198, desired=-238))
    s = snapshot(p, "1.42")
    s["quotes"]["BHP"]["as_of"] = "2026-11-18T14:59:49+00:00"
    assert plan(p, s, now=NOW)[0]["status"] == "BLOCKED_QUOTE"


def test_full_liquidation_automatically_exempt():
    p = package(intent(opening=1, desired=0))
    row = plan(p, snapshot(p, "20"), now=NOW)[0]
    assert row["status"] == "PREVIEW_ONLY"
    assert row["exemption"] == "liquidation"


def test_partial_fill_working_order_and_manual_quote_preserved():
    p = package(intent(desired=10))
    s = snapshot(p)
    s["positions"]["BHP"] = 4
    s["open_orders"] = [
        dict(
            id="123",
            account=p.account,
            symbol="BHP",
            remaining_signed=6,
            limit_price="98.5",
        )
    ]
    row = plan(p, s, now=NOW)[0]
    assert row["remaining"] == 0
    assert row["status"] == "WAIT_WORKING_ORDER"
    assert row["working_orders"][0]["limit_price"] == "98.5"
    s["open_orders"][0]["remaining_signed"] = 100
    assert plan(p, s, now=NOW)[0]["status"] == "MANUAL_RECONCILIATION"
    s["open_orders"] = []
    s["positions"]["BHP"] = 100
    assert plan(p, s, now=NOW)[0]["status"] == "MANUAL_RECONCILIATION"


def test_partial_fill_does_not_evade_large_intent_approval():
    p = package(intent(desired=20))
    s = snapshot(p)
    s["positions"]["BHP"] = 19
    row = plan(p, s, now=NOW)[0]
    assert row["requires_confirmation"]
    assert row["status"] == "REQUIRES_HUMAN_CONFIRMATION"


def test_hedges_deferred_and_fsugy_blocked():
    p = package(
        intent("SPY", desired=1, kind="hedge"), intent("FSUGY", opening=16, desired=0)
    )
    rows = {r["symbol"]: r for r in plan(p, snapshot(p, "740"), now=NOW)}
    assert rows["SPY"]["status"] == "DEFER_ACTUAL_INVENTORY_HEDGE"
    assert rows["FSUGY"]["status"] == "MANUAL_ONLY"
    assert rows["FSUGY"]["manual_only"]


def test_missing_or_malformed_quote_fails_closed():
    p = package(intent(desired=2))
    s = snapshot(p)
    s["quotes"]["BHP"] = dict(
        bid=None,
        ask=None,
        as_of=None,
        data_type="unusable",
        quote_reasons=["MISSING_VALID_BID_ASK_OR_SIZE"],
    )
    row = plan(p, s, now=NOW)[0]
    assert row["status"] == "BLOCKED_QUOTE"


def test_manual_only_without_quotes_preserves_manual_orders_and_inventory():
    p = package(intent("FSUGY", opening=16, desired=0))
    s = snapshot(p)
    s["positions"]["FSUGY"] = 8
    s["quotes"] = {}
    s["open_orders"] = [
        dict(
            id="manual",
            account=p.account,
            symbol="FSUGY",
            remaining_signed=-4,
            limit_price="19.00",
        )
    ]
    row = plan(p, s, now=NOW, exceptions={"FSUGY": "liquidation"})[0]
    assert row["status"] == "MANUAL_ONLY"
    assert row["current"] == 8
    assert row["working_orders"] == s["open_orders"]


def test_quote_side_ages_do_not_use_last_tick_time():
    from datetime import timedelta
    from types import SimpleNamespace as NS
    from comm_ls.execution.ib_readonly import quote_observation

    t = NS(
        contract=NS(symbol="SPY", conId=1, primaryExchange="ARCA", currency="USD"),
        bid=100.0,
        ask=100.1,
        bidSize=10,
        askSize=20,
        last=100.0,
        close=99.0,
        halted=float("nan"),
        marketDataType=1,
        time=NOW,
    )
    q = quote_observation(t, {"bid": NOW - timedelta(seconds=20), "ask": NOW}, now=NOW)
    assert "MISSING_OR_STALE_SIDE_TIMESTAMP" in q["quote_reasons"]
    assert not q["quote_checks_pass"]
    t.bid = -1.0
    assert quote_observation(t, {"bid": NOW, "ask": NOW}, now=NOW)["bid"] is None


@pytest.mark.parametrize(
    "mutation", ["account", "stale", "incomplete", "foreign", "day"]
)
def test_invalid_snapshot_fails_closed(mutation):
    p = package(intent())
    s = snapshot(p)
    if mutation == "account":
        s["account"] = "U21101183"
    if mutation == "stale":
        s["as_of"] = "2026-11-18T14:00:00+00:00"
    if mutation == "incomplete":
        s["complete"] = False
    if mutation == "foreign":
        s["positions"]["UNKNOWN"] = 1
    if mutation == "day":
        s["session_date"] = "2026-11-17"
    with pytest.raises(ValueError):
        plan(p, s, now=NOW)


def test_quote_and_session_gates():
    p = package(intent())
    s = snapshot(p)
    s["quotes"]["BHP"]["data_type"] = "delayed"
    assert plan(p, s, now=NOW)[0]["status"] == "BLOCKED_QUOTE"
    s = snapshot(p)
    s["session_open"] = False
    assert plan(p, s, now=NOW)[0]["status"] == "WAIT_OPEN"


def test_pause_persisted_accounts_isolated_and_revision_blocked(tmp_path):
    path = tmp_path / "journal.sqlite3"
    p = package(intent())
    j = Journal(path)
    assert j.paused("main") and j.paused("crypto")
    j.set_paused("main", False)
    j.register(p)
    j.register(p)  # repeat observation, not a second order
    j.close()
    j = Journal(path)
    assert not j.paused("main") and j.paused("crypto")
    changed = Package(p.book, p.account, p.day, "changed", p.intents)
    with pytest.raises(ValueError):
        j.register(changed)
    assert plan(p, snapshot(p), now=NOW, paused=True)[0]["status"] == "PAUSED"
    j.close()


def make_package(tmp_path):
    path = tmp_path / "targets" / "2026-11-18"
    path.mkdir(parents=True)
    row = dict(
        instrument="BHP",
        instrument_type="stock",
        as_of_date="2026-11-17",
        target_date="2026-11-18",
        current_shares=0,
        rounded_trade_shares=2,
        post_child_shares=2,
        previous_close=100,
        execution_action="BUY",
    )
    for name in ["targets.csv", "orders.csv"]:
        with (path / name).open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=row)
            w.writeheader()
            w.writerow(row)
    (path / "beta_publication.json").write_text(
        json.dumps(
            dict(
                beta_mode="legacy_daily_beta",
                as_of="2026-11-17",
                target_date="2026-11-18",
            )
        )
    )
    return path


def test_package_hash_and_order_consistency(tmp_path):
    path = make_package(tmp_path)
    p = load_package(path, book="main", day="2026-11-18")
    assert p.account == "U20528890"
    assert load_package(path, book="main", day=p.day).digest == p.digest
    with (path / "orders.csv").open("a") as f:
        f.write((path / "orders.csv").read_text().splitlines()[1] + "\n")
    with pytest.raises(ValueError):
        load_package(path, book="main", day=p.day)


def test_wrong_book_and_cached_manifest_rejected(tmp_path):
    path = make_package(tmp_path)
    with pytest.raises(ValueError):
        load_package(path, book="crypto", day="2026-11-18")
    meta = path / "beta_publication.json"
    meta.write_text(json.dumps(dict(beta_mode="cached", target_date="2026-11-18")))
    with pytest.raises(ValueError):
        load_package(path, book="main", day="2026-11-18")


def test_account_manual_drift_blocks_other_candidates():
    p = package(intent("BHP"), intent("RIO"))
    s = snapshot(p)
    s["positions"]["BHP"] = 100
    rows = {r["symbol"]: r for r in plan(p, s, now=NOW)}
    assert rows["BHP"]["status"] == "MANUAL_RECONCILIATION"
    assert rows["RIO"]["status"] == "BLOCKED_ACCOUNT_RECONCILIATION"


def test_sort_large_first_with_stocks_before_hedges():
    p = package(
        intent("SMALL", desired=2),
        intent("LARGE", desired=6),
        intent("SPY", desired=20, kind="hedge"),
    )
    rows = plan(p, snapshot(p), now=NOW)
    assert [r["symbol"] for r in rows] == ["LARGE", "SMALL", "SPY"]
    assert rows[-1]["requires_confirmation"]


def test_snapshot_replay_with_actual_fills_does_not_reorder():
    p = package(intent(desired=2))
    s = snapshot(p)
    s["positions"]["BHP"] = 2
    for _ in range(3):
        row = plan(p, s, now=NOW)[0]
        assert row["remaining"] == 0
        assert row["status"] == "NO_TRADE"


def test_cli_demo_both_accounts_never_enables_submission(tmp_path, monkeypatch, capsys):
    from comm_ls.execution.__main__ import main

    main_path = make_package(tmp_path)
    crypto_path = tmp_path / "targets-crypto" / "2026-11-18"
    import shutil

    shutil.copytree(main_path, crypto_path)
    state = str(tmp_path / "state.sqlite3")
    monkeypatch.setattr(
        "sys.argv", ["executor", "--state", state, "resume", "--book", "all"]
    )
    main()
    capsys.readouterr()
    for book, path, account in [
        ("main", main_path, "U20528890"),
        ("crypto", crypto_path, "U21101183"),
    ]:
        monkeypatch.setattr(
            "sys.argv",
            [
                "executor",
                "--state",
                state,
                "demo",
                "--book",
                book,
                "--package",
                str(path),
                "--date",
                "2026-11-18",
            ],
        )
        main()
        out = json.loads(capsys.readouterr().out)
        assert out["can_submit"] is False
        assert out["mode"] == "SYNTHETIC_DEMO"
        assert out["account"] == account
