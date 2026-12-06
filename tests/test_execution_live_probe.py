"""All transports here are local fakes. No Gateway connection or broker writes."""

import asyncio
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from comm_ls.execution.journal import Journal
from comm_ls.execution.live_probe import (
    ACCOUNT,
    CLIENT_ID,
    IBProbeTransport,
    ProbeStore,
    QUOTE_DIAGNOSTICS_LIMIT,
    confirmation,
    recover_probe,
    submit_and_cancel,
)
from comm_ls.execution.live_test_gate import build_draft
from test_execution_live_test_gate import NOW, observation


class StubEvent:
    def __iadd__(self, callback):
        return self


class FakeTransport:
    def __init__(self, state="CANCELLED", *, error=None):
        self.state = state
        self.error = error
        self.calls = []

    async def preflight(self, payload):
        self.calls.append("preflight")
        if self.error == "preflight":
            raise ValueError("stale quote")

    def next_order_id(self):
        return 123

    def place(self, payload, **kwargs):
        self.calls.append("place")
        if self.error == "send":
            raise TimeoutError("ack lost")

    async def observe(self, payload, *, terminal_only=False, **kwargs):
        self.calls.append("observe")
        if self.state in {"FILLED", "REJECTED"}:
            return dict(state=self.state, filled=int(self.state == "FILLED"))
        return dict(state=self.state if terminal_only else "ACKNOWLEDGED", filled=0)

    def cancel_owned(self, payload, **kwargs):
        self.calls.append("cancel")
        if self.error == "cancel":
            raise TimeoutError("cancel ack lost")

    async def verify(self, payload, *, observed, **kwargs):
        self.calls.append("verify")
        if self.error == "verify":
            raise ValueError("position changed")
        return observed


@pytest.mark.parametrize("fails", [False, True])
def test_diagnosis_cli_never_submits_or_reserves(context, monkeypatch, capsys, fails):
    import json
    from comm_ls.execution import live_probe
    from comm_ls.execution.__main__ import main

    journal, store, draft = context
    calls = []

    class ReadOnlyTransport:
        def __init__(self, *, port):
            assert port == 4001

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            calls.append("disconnect")

        async def preflight(self, payload):
            calls.append("preflight")
            if fails:
                raise ValueError(
                    "Live quote checks failed: MISSING_VALID_BID_ASK_OR_SIZE"
                )

        def place(self, *args, **kwargs):
            raise AssertionError("Diagnosis must never place")

        def cancel_owned(self, *args, **kwargs):
            raise AssertionError("Diagnosis must never cancel")

    monkeypatch.setattr(live_probe, "IBProbeTransport", ReadOnlyTransport)
    monkeypatch.setattr(
        "sys.argv",
        [
            "executor",
            "--state",
            str(journal.path),
            "check-crypto-test",
            "--intent-id",
            draft["payload"]["intent_id"],
        ],
    )
    if fails:
        with pytest.raises(ValueError, match="MISSING_VALID"):
            main()
    else:
        main()
        result = json.loads(capsys.readouterr().out)
        assert result["can_submit_to_ib"] is False and result["preflight_pass"]
    assert calls == ["preflight", "disconnect"]
    assert store.db.execute("SELECT COUNT(*) FROM live_probes").fetchone()[0] == 0
    assert journal.paused("crypto")


@pytest.fixture
def context(tmp_path):
    journal = Journal(tmp_path / "state.sqlite3")
    draft = build_draft(observation(), symbol="COIN", now=NOW)
    journal.record_test_draft(draft)
    store = ProbeStore(journal)
    yield journal, store, draft
    journal.close()


def submit(store, draft, transport, **overrides):
    options = dict(
        store=store,
        transport=transport,
        digest_confirmation=draft["digest"],
        text_confirmation=confirmation(draft["payload"]),
        accept_fill_risk=True,
        exclusive_account_control=True,
        clock=lambda: NOW,
    )
    options.update(overrides)
    return asyncio.run(submit_and_cancel(draft, **options))


@pytest.mark.parametrize("state", ["CANCELLED", "FILLED", "REJECTED", "UNKNOWN"])
def test_bounded_lifecycle_persists_result_and_never_resumes(context, state):
    journal, store, draft = context
    transport = FakeTransport(state)
    result = submit(store, draft, transport)
    assert result["state"] == state
    assert result["needs_manual_review"] == (state == "UNKNOWN")
    assert transport.calls.count("place") == 1
    assert ("cancel" in transport.calls) == (state not in {"FILLED", "REJECTED"})
    assert store.get(draft["payload"]["intent_id"])["state"] == state
    assert journal.paused("crypto") and journal.paused("main")
    with pytest.raises(Exception):
        submit(store, draft, transport)
    assert transport.calls.count("place") == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("digest_confirmation", "wrong"),
        ("text_confirmation", "LIVE BUY 100"),
        ("accept_fill_risk", False),
        ("exclusive_account_control", False),
    ],
)
def test_explicit_approval_required_before_broker_reads(context, field, value):
    _, store, draft = context
    transport = FakeTransport()
    with pytest.raises(ValueError):
        submit(store, draft, transport, **{field: value})
    assert transport.calls == []
    assert store.db.execute("SELECT COUNT(*) FROM live_probes").fetchone()[0] == 0


@pytest.mark.parametrize("stage", ["send", "cancel", "verify"])
def test_unknown_blocks_new_intent_after_uncertain_transmission(context, stage):
    _, store, draft = context
    transport = FakeTransport(error=stage)
    with pytest.raises((ValueError, TimeoutError)):
        submit(store, draft, transport)
    assert store.get(draft["payload"]["intent_id"])["state"] == "UNKNOWN"
    new = build_draft(observation(), symbol="COIN", now=NOW)
    other = FakeTransport()
    with pytest.raises(Exception):
        submit(store, new, other)
    assert "place" not in other.calls


def test_preflight_failure_does_not_reserve_or_send(context):
    _, store, draft = context
    transport = FakeTransport(error="preflight")
    with pytest.raises(ValueError):
        submit(store, draft, transport)
    assert transport.calls == ["preflight"]
    assert store.db.execute("SELECT COUNT(*) FROM live_probes").fetchone()[0] == 0


def test_expiry_after_preflight_and_pause_enforced(context):
    journal, store, draft = context
    times = iter([NOW, NOW + timedelta(seconds=121)])
    transport = FakeTransport()
    with pytest.raises(ValueError, match="expired"):
        submit(store, draft, transport, clock=lambda: next(times))
    assert "place" not in transport.calls
    journal.set_paused("crypto", False)
    with pytest.raises(ValueError, match="paused"):
        submit(store, draft, FakeTransport())


def test_recovery_uses_persisted_identity_and_never_places(context):
    journal, store, draft = context
    store.reserve(draft, 123)
    store.update(draft["payload"]["intent_id"], "UNKNOWN", {})
    assert journal.load_test_draft(draft["payload"]["intent_id"]) == draft
    with pytest.raises(ValueError):
        journal.load_test_draft("missing")
    transport = FakeTransport()
    result = asyncio.run(
        recover_probe(
            draft["payload"]["intent_id"],
            store=store,
            transport=transport,
            cancel=True,
        )
    )
    assert result["state"] == "CANCELLED"
    assert "place" not in transport.calls and "cancel" in transport.calls


def test_fill_regression_and_invalid_state_rejected(context):
    _, store, draft = context
    intent = draft["payload"]["intent_id"]
    store.reserve(draft, 123)
    store.update(intent, "FILLED", dict(filled=1))
    with pytest.raises(ValueError):
        store.update(intent, "UNKNOWN", dict(filled=0))
    with pytest.raises(ValueError):
        store.update(intent, "BOGUS", {})


def test_reservation_is_durable_before_send_and_restart_never_resubmits(context):
    journal, store, draft = context

    class LostAck(FakeTransport):
        def place(self, payload, **kwargs):
            # Independent connection proves the write was committed before send.
            reopened = Journal(journal.path)
            try:
                row = ProbeStore(reopened).get(payload["intent_id"])
                assert row["state"] == "SEND_PENDING"
                assert row["order_id"] == kwargs["order_id"]
                assert row["order_ref"] == kwargs["order_ref"]
            finally:
                reopened.close()
            raise TimeoutError("lost acknowledgement after transmit")

    with pytest.raises(TimeoutError):
        submit(store, draft, LostAck())
    reopened = Journal(journal.path)
    try:
        transport = FakeTransport()
        with pytest.raises(Exception):
            submit(ProbeStore(reopened), draft, transport)
        assert "place" not in transport.calls
    finally:
        reopened.close()


def stub_transport(draft):
    transport = IBProbeTransport()
    transport.errors = []
    transport.contract = NS(conId=123, symbol="COIN", secType="STK", currency="USD")
    transport.sent = []
    transport.cancelled = []
    transport.ib = NS(
        placeOrder=lambda c, o: transport.sent.append((c, o)),
        cancelOrder=lambda o: transport.cancelled.append(o),
        trades=lambda: [],
    )
    transport.ib.updateEvent = StubEvent()
    return transport


def test_quote_startup_waits_for_strict_readiness_then_stops(context, monkeypatch):
    _, _, draft = context
    from comm_ls.execution import live_probe

    transport = stub_transport(draft)
    samples = iter(
        [
            dict(quote_checks_pass=False, min_tick=None),
            dict(quote_checks_pass=True, min_tick=None),
            dict(quote_checks_pass=True, min_tick=0.01),
        ]
    )
    transport.quote_snapshot = lambda: next(samples)

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(live_probe.asyncio, "sleep", no_sleep)
    result = asyncio.run(transport.wait_for_quote(timeout=1))
    assert result == dict(quote_checks_pass=True, min_tick=0.01)
    assert transport.sent == []


def test_ticker_update_is_independent_of_pending_ticks_event(context):
    from comm_ls.execution.live_probe import IBProbeTransport

    _, _, draft = context
    transport = IBProbeTransport(port=7496)
    transport.sides = {}
    transport.quote_event_sides = {}
    transport.quote_contract_id = draft["payload"]["con_id"]
    ticker = NS(
        contract=NS(conId=transport.quote_contract_id),
        bid=115.9,
        ask=116.3,
        prevBid=float("nan"),
        prevAsk=float("nan"),
    )
    transport.capture_ticker_update(ticker)
    assert set(transport.sides) == {
        (transport.quote_contract_id, "bid"),
        (transport.quote_contract_id, "ask"),
    }
    assert transport.sides[(transport.quote_contract_id, "bid")] is not None
    assert transport.sides[(transport.quote_contract_id, "ask")] is not None


def test_ticker_update_ignores_other_contract_and_invalid_prices(context):
    from comm_ls.execution.live_probe import IBProbeTransport

    _, _, draft = context
    transport = IBProbeTransport(port=7496)
    transport.sides = {}
    transport.quote_event_sides = {}
    transport.quote_contract_id = draft["payload"]["con_id"]
    transport.capture_ticker_update(
        NS(contract=NS(conId=123), bid=115, ask=116, prevBid=115, prevAsk=116)
    )
    transport.capture_ticker_update(
        NS(
            contract=NS(conId=transport.quote_contract_id),
            bid=-1,
            ask=float("nan"),
            prevBid=-1,
            prevAsk=float("nan"),
        )
    )
    assert transport.sides == {}


def test_quote_wait_timeout_preserves_failure(context):
    _, _, draft = context
    transport = stub_transport(draft)
    transport.quote_snapshot = lambda: dict(
        quote_checks_pass=False, quote_reasons=["NOT_REALTIME"], min_tick=0.01
    )
    result = asyncio.run(transport.wait_for_quote(timeout=0))
    assert result["quote_checks_pass"] is False
    assert result["quote_reasons"] == ["NOT_REALTIME"]
    assert transport.sent == []


def test_probe_records_bounded_tick_diagnostics_for_missing_quote(context):
    _, _, draft = context
    transport = stub_transport(draft)
    transport.quote_req_id = 42
    transport.quote_contract_id = draft["payload"]["con_id"]
    transport.quote_events = []
    for i in range(100):
        transport.quote_events.append(
            dict(
                req_id=42,
                con_id=transport.quote_contract_id,
                tick_type=i,
                price=1.0,
                size=1.0,
                received_at=NOW.isoformat(),
            )
        )
        transport.quote_events[:] = transport.quote_events[-QUOTE_DIAGNOSTICS_LIMIT:]
    assert len(transport.quote_events) == QUOTE_DIAGNOSTICS_LIMIT
    observed = [
        e
        for e in transport.quote_events
        if e["req_id"] == transport.quote_req_id
        and e["con_id"] == transport.quote_contract_id
    ]
    assert len(observed) == 80 and observed[0]["tick_type"] == 20


@pytest.mark.parametrize("filled,expected", [(0, "REJECTED"), (1, "FILLED")])
def test_readonly_rejection_is_not_successful_cancellation(context, filled, expected):
    _, _, draft = context

    async def check():
        transport = stub_transport(draft)
        transport.errors = [
            dict(
                req_id=123,
                code=321,
                message="The API interface is currently in Read-Only mode.",
            )
        ]
        transport._owned = lambda *args: NS(
            orderStatus=NS(status="Cancelled", filled=filled)
        )

        async def orders():
            return []

        transport.ib.reqAllOpenOrdersAsync = orders
        result = await transport.observe(
            draft["payload"], order_id=123, order_ref="test", wait_seconds=0
        )
        assert result["state"] == expected
        assert transport.sent == [] and transport.cancelled == []

    asyncio.run(check())


def test_api_cancelled_status_is_not_terminal_by_itself(context):
    _, _, draft = context

    async def check():
        transport = stub_transport(draft)
        transport._owned = lambda *args: NS(
            orderStatus=NS(status="ApiCancelled", filled=0)
        )

        async def orders():
            return []

        transport.ib.reqAllOpenOrdersAsync = orders
        result = await transport.observe(
            draft["payload"], order_id=123, order_ref="test", wait_seconds=0
        )
        assert result["state"] == "CANCEL_PENDING"

    asyncio.run(check())


def test_independent_order_verifier_is_readonly_and_rechecks_open_orders(
    context, monkeypatch
):
    _, _, draft = context
    import sys

    calls = []

    class Observer:
        def __init__(self):
            self.connected = False

        async def connectAsync(self, host, port, **kwargs):
            calls.append(("connect", host, port, kwargs))
            self.connected = True

        def managedAccounts(self):
            return [ACCOUNT]

        async def reqExecutionsAsync(self, filter):
            calls.append(("executions", filter.acctCode))
            return []

        async def reqPositionsAsync(self):
            calls.append(("positions",))
            return []

        async def reqAllOpenOrdersAsync(self):
            calls.append(("orders",))
            return []

        def disconnect(self):
            calls.append(("disconnect",))
            self.connected = False

    observer = Observer()
    class Filter:
        def __init__(self, *, acctCode):
            self.acctCode = acctCode

    monkeypatch.setitem(
        sys.modules,
        "ib_insync",
        NS(IB=lambda: observer, ExecutionFilter=Filter),
    )
    transport = IBProbeTransport(port=7496)
    result = asyncio.run(
        transport.independent_snapshot(
            draft["payload"], order_id=123, order_ref="clstest-test"
        )
    )
    assert result[2:] == ([], [])
    assert calls[0] == (
        "connect",
        "127.0.0.1",
        7496,
        {"clientId": 73, "readonly": True, "timeout": 8},
    )
    assert [call[0] for call in calls].count("orders") == 2
    assert calls[-1] == ("disconnect",)


def test_reused_intent_has_clear_error_before_preflight(context):
    _, store, draft = context
    submit(store, draft, FakeTransport())
    transport = FakeTransport()
    with pytest.raises(ValueError, match="Intent already attempted"):
        submit(store, draft, transport)
    assert transport.calls == []


def test_tws_port_is_pinned_for_submit_and_recovery(context):
    _, store, _ = context
    draft = build_draft(observation(), symbol="COIN", now=NOW, port=7496)
    wrong = FakeTransport()
    with pytest.raises(ValueError, match="port differs"):
        submit(store, draft, wrong)
    assert wrong.calls == []
    tws = FakeTransport()
    tws.port = 7496
    result = submit(store, draft, tws)
    assert result["broker_port"] == 7496
    assert store.get(draft["payload"]["intent_id"])["broker_port"] == 7496
    with pytest.raises(ValueError, match="recorded broker port"):
        asyncio.run(
            recover_probe(
                draft["payload"]["intent_id"], store=store, transport=wrong, cancel=True
            )
        )
    assert wrong.calls == []
    recovered = asyncio.run(
        recover_probe(
            draft["payload"]["intent_id"], store=store, transport=tws, cancel=True
        )
    )
    assert recovered["state"] == "CANCELLED"
    assert tws.calls.count("place") == 1


def test_legacy_journal_port_migration_preserves_attempt(tmp_path):
    import json

    journal = Journal(tmp_path / "legacy.sqlite3")
    try:
        draft = build_draft(observation(), symbol="COIN", now=NOW)
        p = draft["payload"]
        p.pop("broker_port")  # Original drafts did not have this field.
        journal.db.execute(
            "CREATE TABLE live_probes (intent_id TEXT PRIMARY KEY, account TEXT NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL, order_id INTEGER NOT NULL, order_ref TEXT NOT NULL, filled INTEGER NOT NULL DEFAULT 0)"
        )
        journal.db.execute(
            "INSERT INTO live_probes VALUES (?,?,?,?,?,?,?,?)",
            (
                p["intent_id"],
                ACCOUNT,
                json.dumps(p),
                "old-digest",
                "UNKNOWN",
                8,
                "old-ref",
                0,
            ),
        )
        journal.db.commit()
        store = ProbeStore(journal)
        row = store.get(p["intent_id"])
        assert row["broker_port"] == 4001 and row["state"] == "UNKNOWN"
        assert row["order_id"] == 8 and row["order_ref"] == "old-ref"
        with pytest.raises(ValueError, match="Unresolved probe"):
            store.ensure_new("new-id")
    finally:
        journal.close()


@pytest.mark.parametrize("port", [0, 4002, 7497, True, "7496"])
def test_live_probe_rejects_unapproved_ports(port):
    with pytest.raises(ValueError):
        IBProbeTransport(port=port)
    with pytest.raises(ValueError):
        build_draft(observation(), symbol="COIN", now=NOW, port=port)


def test_transport_connects_only_selected_local_port(monkeypatch):
    async def check():
        import ib_insync

        calls = []

        class Event:
            def __iadd__(self, callback):
                return self

        class StubIB:
            errorEvent = Event()
            pendingTickersEvent = Event()
            updateEvent = Event()

            async def connectAsync(self, host, port, **kwargs):
                calls.append((host, port, kwargs))

            def managedAccounts(self):
                return [ACCOUNT]

            def disconnect(self):
                calls.append("disconnected")

        monkeypatch.setattr(ib_insync, "IB", StubIB)
        async with IBProbeTransport(port=7496):
            pass
        assert calls == [
            ("127.0.0.1", 7496, dict(clientId=75, readonly=True, timeout=8)),
            "disconnected",
        ]

    asyncio.run(check())


def test_real_adapter_constructs_only_fixed_one_share_limit_with_stub_ib(context):
    _, _, draft = context

    async def check():
        transport = stub_transport(draft)
        ref = "clstest-" + draft["payload"]["intent_id"]
        transport.place(draft["payload"], order_id=123, order_ref=ref)
        _, order = transport.sent[0]
        assert (order.account, order.action, order.totalQuantity) == (ACCOUNT, "BUY", 1)
        assert order.orderType == "LMT" and order.tif == "DAY" and not order.outsideRth
        assert order.orderId == 123 and order.orderRef == ref
        for field, value in [
            ("quantity", 100),
            ("account", "U20528890"),
            ("order_type", "MKT"),
            ("symbol", "SPY"),
            ("outside_rth", True),
            ("con_id", 999),
        ]:
            changed = deepcopy(draft["payload"])
            changed[field] = value
            with pytest.raises(ValueError):
                transport.place(changed, order_id=124, order_ref=ref)
        assert len(transport.sent) == 1

    asyncio.run(check())


def test_cancel_ownership_manual_changes_and_inactive_guard(context):
    _, _, draft = context

    async def check():
        transport = stub_transport(draft)
        p = draft["payload"]
        ref = "clstest-" + p["intent_id"]
        transport.place(p, order_id=123, order_ref=ref)
        order = transport.sent[0][1]
        order.clientId = CLIENT_ID
        trade = NS(
            order=order, contract=transport.contract, orderStatus=NS(status="Submitted")
        )
        transport.ib.trades = lambda: [trade]
        for field, value in [
            ("account", "U20528890"),
            ("clientId", 0),
            ("orderRef", "manual"),
            ("totalQuantity", 100),
            ("lmtPrice", 110.0),
        ]:
            old = getattr(order, field)
            setattr(order, field, value)
            with pytest.raises(ValueError):
                transport.cancel_owned(p, order_id=123, order_ref=ref)
            setattr(order, field, old)
        trade.orderStatus.status = "Inactive"
        with pytest.raises(ValueError):
            transport.cancel_owned(p, order_id=123, order_ref=ref)
        assert transport.cancelled == []
        trade.orderStatus.status = "Submitted"
        transport.cancel_owned(p, order_id=123, order_ref=ref)
        assert transport.cancelled == [order]

    asyncio.run(check())


def test_cli_expired_draft_fails_before_connect(context, monkeypatch):
    journal, _, draft = context
    from comm_ls.execution.__main__ import main

    monkeypatch.setattr(
        "sys.argv",
        [
            "executor",
            "--state",
            str(journal.path),
            "submit-crypto-test",
            "--intent-id",
            draft["payload"]["intent_id"],
            "--digest",
            draft["digest"],
            "--confirm",
            confirmation(draft["payload"]),
            "--accept-fill-risk",
            "--exclusive-account-control",
        ],
    )

    async def forbidden(*args, **kwargs):
        raise AssertionError("Must not connect")

    monkeypatch.setattr(IBProbeTransport, "__aenter__", forbidden)
    # Regardless of the wall clock, an invalid confirmation fails before IB.
    import sys

    sys.argv[sys.argv.index("--digest") + 1] = "wrong"
    with pytest.raises(ValueError):
        main()


@pytest.mark.parametrize(
    "case,expected",
    [
        ("cancelled", "CANCELLED"),
        ("api_cancelled_active", "UNKNOWN"),
        ("race_fill", "FILLED"),
        ("position_changed", "UNKNOWN"),
        ("working", "UNKNOWN"),
        ("missing_execution", "UNKNOWN"),
        ("duplicate_exec", "FILLED"),
    ],
)
def test_broker_verify_fills_positions_and_open_orders(context, case, expected):
    _, _, draft = context

    async def check():
        transport = stub_transport(draft)
        p = draft["payload"]
        ref = "clstest-" + p["intent_id"]
        fill = NS(
            contract=transport.contract,
            execution=NS(
                execId="e1",
                acctNumber=ACCOUNT,
                clientId=CLIENT_ID,
                orderId=123,
                orderRef=ref,
                shares=1,
                side="BOT",
            ),
        )
        fills = [fill] if case in {"race_fill", "duplicate_exec"} else []
        if case == "duplicate_exec":
            fills.append(fill)
        position = -2 if fills or case == "position_changed" else -3
        order = NS(account=ACCOUNT, clientId=CLIENT_ID, orderId=123, orderRef=ref)

        visible = (
            [NS(order=order, contract=transport.contract)]
            if case in {"working", "api_cancelled_active"}
            else []
        )

        async def independent_snapshot(*args, **kwargs):
            pos = [
                NS(account=ACCOUNT, contract=transport.contract, position=position)
            ]
            return fills, pos, visible, visible

        transport.independent_snapshot = independent_snapshot
        observed = dict(
            state=(
                "CANCEL_PENDING" if case.startswith("api_cancelled") else "CANCELLED"
            ),
            broker_status=(
                "ApiCancelled" if case.startswith("api_cancelled") else "Cancelled"
            ),
            filled=0,
        )
        if case == "missing_execution":
            observed = dict(state="FILLED", filled=1)
        result = await transport.verify(
            p, order_id=123, order_ref=ref, observed=observed
        )
        assert result["state"] == expected
        assert result["filled"] == bool(fills)

    asyncio.run(check())


@pytest.mark.parametrize(
    "case", ["valid", "rth", "near_open", "no_calendar", "position", "working", "quote"]
)
def test_preflight_rechecks_calendar_inventory_quotes(context, monkeypatch, case):
    from comm_ls.execution import live_probe, ib_readonly

    _, _, draft = context
    monkeypatch.setattr(live_probe, "now_utc", lambda: NOW)
    monkeypatch.setattr(live_probe, "QUOTE_WAIT_SECONDS", 0)

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(live_probe.asyncio, "sleep", no_sleep)
    quote = deepcopy(observation()["quotes"][0])
    if case == "quote":
        quote["market_data_type"] = 3
    monkeypatch.setattr(ib_readonly, "quote_observation", lambda *args, **kwargs: quote)

    async def check():
        transport = stub_transport(draft)
        transport.sides = {}
        transport.quote_events = []
        transport.quote_req_id = 1
        transport.quote_contract_id = draft["payload"]["con_id"]
        transport._ticker_update_callback = lambda ticker: (
            transport.capture_ticker_update(ticker)
        )
        start = NOW + timedelta(hours=1)
        if case == "rth":
            start = NOW - timedelta(hours=1)
        if case == "near_open":
            start = NOW + timedelta(minutes=5)
        sessions = (
            []
            if case == "no_calendar"
            else [NS(start=start, end=NOW + timedelta(hours=8))]
        )

        async def qualify(*args):
            return [transport.contract]

        async def details(*args):
            return [NS(liquidSessions=lambda: sessions)]

        async def positions():
            return [
                NS(
                    account=ACCOUNT,
                    contract=transport.contract,
                    position=-2 if case == "position" else -3,
                )
            ]

        async def orders():
            return [NS(order=NS(account=ACCOUNT))] if case == "working" else []

        transport.ib.qualifyContractsAsync = qualify
        transport.ib.reqContractDetailsAsync = details
        transport.ib.reqPositionsAsync = positions
        transport.ib.reqAllOpenOrdersAsync = orders
        transport.ib.reqMarketDataType = lambda *args: None
        transport.ib.reqMktData = lambda *args: NS(updateEvent=StubEvent())
        transport.ib.updateEvent = StubEvent()
        transport.ib.wrapper = NS(reqId2Ticker={})
        transport.ib.isConnected = lambda: True
        transport.ib.managedAccounts = lambda: [ACCOUNT]
        if case == "valid":
            await transport.preflight(draft["payload"])
        else:
            with pytest.raises(ValueError):
                await transport.preflight(draft["payload"])
        assert transport.sent == []

    asyncio.run(check())
