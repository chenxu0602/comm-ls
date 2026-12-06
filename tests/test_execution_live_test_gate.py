from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from comm_ls.execution.live_test_gate import (
    ACCOUNT,
    build_draft,
    digest,
    validate_draft,
)


NOW = datetime(2026, 11, 18, 15, tzinfo=timezone.utc)


def observation():
    return dict(
        mode="IB_READ_ONLY_OBSERVATION",
        connected=True,
        request_failures=[],
        observed_at=NOW.isoformat(),
        managed_accounts=[ACCOUNT],
        accounts={
            "crypto": dict(
                account=ACCOUNT,
                open_orders=[],
                positions=[
                    dict(
                        symbol="COIN",
                        con_id=123,
                        security_type="STK",
                        currency="USD",
                        quantity="-3",
                    )
                ],
            )
        },
        quotes=[
            dict(
                symbol="COIN",
                con_id=123,
                currency="USD",
                quote_checks_pass=True,
                market_data_type=1,
                bid=115.03,
                ask=115.05,
                min_tick=0.01,
                bid_received_at=NOW.isoformat(),
                ask_received_at=NOW.isoformat(),
            )
        ],
    )


def test_candidate_is_crypto_buy1_cover_and_not_authorized():
    draft = build_draft(observation(), symbol="COIN", now=NOW)
    p = validate_draft(draft, now=NOW)
    assert draft["state"] == "DRAFT_NOT_APPROVED"
    assert draft["can_submit_to_ib"] is False
    assert p["account"] == ACCOUNT and p["action"] == "BUY" and p["quantity"] == 1
    assert p["expected_position"] == -3 and p["expected_position_if_filled"] == -2
    assert p["limit_price"] == "115.03"
    assert p["order_type"] == "LMT" and p["outside_rth"] is False and p["tif"] == "DAY"


def test_quote_failure_reports_specific_snapshot_evidence():
    o = observation()
    o["quotes"][0].update(
        quote_checks_pass=False,
        quote_reasons=["MISSING_VALID_BID_ASK_OR_SIZE"],
        bid_size=None,
    )
    with pytest.raises(ValueError, match="MISSING_VALID_BID_ASK_OR_SIZE") as failure:
        build_draft(o, symbol="COIN", now=NOW)
    assert '"market_data_type": 1' in str(failure.value)
    assert '"bid_size": null' in str(failure.value)


@pytest.mark.parametrize(
    "case",
    [
        "wrong_account",
        "working_order",
        "long",
        "flat",
        "duplicate",
        "contract",
        "failed_request",
        "stale_snapshot",
        "stale_bid",
        "delayed",
        "wide",
        "missing_tick",
        "over1000",
    ],
)
def test_readonly_preparation_blocks_unsafe_context(case):
    o = observation()
    a = o["accounts"]["crypto"]
    q = o["quotes"][0]
    if case == "wrong_account":
        a["account"] = "U20528890"
    if case == "working_order":
        a["open_orders"] = [{"id": 1}]
    if case == "long":
        a["positions"][0]["quantity"] = "3"
    if case == "flat":
        a["positions"][0]["quantity"] = "0"
    if case == "duplicate":
        a["positions"].append(deepcopy(a["positions"][0]))
    if case == "contract":
        a["positions"][0]["con_id"] = 999
    if case == "failed_request":
        o["request_failures"] = [{"request": "positions"}]
    if case == "stale_snapshot":
        o["observed_at"] = (NOW - timedelta(seconds=11)).isoformat()
    if case == "stale_bid":
        q["bid_received_at"] = (NOW - timedelta(seconds=11)).isoformat()
    if case == "delayed":
        q["market_data_type"] = 3
    if case == "wide":
        q["ask"] = 200
    if case == "missing_tick":
        q["min_tick"] = None
    if case == "over1000":
        q.update(bid=1100, ask=1100.1)
    with pytest.raises(ValueError):
        build_draft(o, symbol="COIN", now=NOW)


def test_changed_quantity_expiry_and_even_rehashed_out_of_scope_rejected():
    draft = build_draft(observation(), symbol="COIN", now=NOW)
    changed = deepcopy(draft)
    changed["payload"]["quantity"] = 100
    with pytest.raises(ValueError, match="changed"):
        validate_draft(changed, now=NOW)
    changed["digest"] = digest(changed["payload"])
    with pytest.raises(ValueError, match="scope"):
        validate_draft(changed, now=NOW)
    with pytest.raises(ValueError, match="expired"):
        validate_draft(draft, now=NOW + timedelta(seconds=121))
    with pytest.raises(ValueError):
        build_draft(observation(), symbol="FSUGY", now=NOW)


def test_draft_record_does_not_resume_or_approve(tmp_path):
    from comm_ls.execution.journal import Journal

    j = Journal(tmp_path / "journal.sqlite3")
    try:
        draft = build_draft(observation(), symbol="COIN", now=NOW)
        j.record_test_draft(draft)
        assert j.paused("crypto") and j.paused("main")
        assert (
            j.db.execute("SELECT kind FROM events").fetchone()[0]
            == "live_test_draft_not_approved"
        )
    finally:
        j.close()


@pytest.mark.parametrize(
    "field,value",
    [
        ("account", "U20528890"),
        ("action", "SELL"),
        ("order_type", "MKT"),
        ("outside_rth", True),
        ("expected_position_if_filled", 100),
        ("currency", "HKD"),
        ("con_id", 0),
    ],
)
def test_independent_draft_scope_checks_even_if_rehashed(field, value):
    draft = build_draft(observation(), symbol="COIN", now=NOW)
    draft["payload"][field] = value
    draft["digest"] = digest(draft["payload"])
    with pytest.raises(ValueError):
        validate_draft(draft, now=NOW)


def test_prepare_cli_is_readonly_not_submit(tmp_path, monkeypatch, capsys):
    import json
    from comm_ls.execution import live_test_gate
    from comm_ls.execution.__main__ import main

    async def fake_prepare(**kwargs):
        assert kwargs["symbol"] == "COIN"
        return build_draft(observation(), symbol="COIN", now=NOW)

    monkeypatch.setattr(live_test_gate, "prepare_readonly", fake_prepare)
    monkeypatch.setattr(
        "sys.argv",
        [
            "executor",
            "--state",
            str(tmp_path / "state.sqlite3"),
            "prepare-crypto-test",
            "--symbol",
            "COIN",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["can_submit_to_ib"] is False
    assert result["state"] == "DRAFT_NOT_APPROVED"


def test_prepare_tws_routes_readonly_and_binds_port(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from comm_ls.execution import live_test_gate

    async def collect(**kwargs):
        assert kwargs["port"] == 7496
        assert kwargs["quote_wait_seconds"] == 8
        assert kwargs["seconds"] == 0
        assert kwargs["books"] == ("crypto",)
        return observation()

    monkeypatch.setattr(live_test_gate, "collect_readonly", collect)
    monkeypatch.setattr(live_test_gate, "datetime", SimpleNamespace(now=lambda tz: NOW))
    draft = asyncio.run(live_test_gate.prepare_readonly(symbol="COIN", port=7496))
    assert validate_draft(draft, now=NOW)["broker_port"] == 7496
    draft["payload"]["broker_port"] = 4001
    with pytest.raises(ValueError, match="changed"):
        validate_draft(draft, now=NOW)
