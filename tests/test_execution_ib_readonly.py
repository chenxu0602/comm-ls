import asyncio
from contextlib import aclosing
from types import SimpleNamespace as NS

import pytest

from comm_ls.execution import ib_readonly as adapter


class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def emit(self, *args):
        for handler in self.handlers:
            handler(*args)


class ReadOnlyFake:
    """Fake intentionally has NO placeOrder/cancelOrder/reqAutoOpenOrders."""

    def __init__(self):
        self.errorEvent = Event()
        self.pendingTickersEvent = Event()
        self.connected = False
        self.calls = []
        self.accounts = ["U20528890", "U21101183", "U17068182"]

    async def connectAsync(self, host, port, **kwargs):
        assert host == "127.0.0.1"
        assert kwargs["readonly"] is True
        assert kwargs["clientId"] > 0
        self.calls.append("connect_readonly")
        self.connected = True

    def managedAccounts(self):
        return self.accounts

    def isConnected(self):
        return self.connected

    async def reqCurrentTimeAsync(self):
        return adapter._now()

    def reqMarketDataType(self, kind):
        assert kind == 1

    async def qualifyContractsAsync(self, contract):
        return [contract]

    def reqMktData(self, contract, generic, snapshot, regulatory):
        assert generic == "" and snapshot is False and regulatory is False
        t = NS(
            contract=contract,
            bid=100.0,
            ask=100.1,
            bidSize=10,
            askSize=10,
            last=100.0,
            close=99.0,
            halted=0,
            marketDataType=1,
            ticks=[NS(tickType=1), NS(tickType=2)],
        )
        self.pendingTickersEvent.emit([t])
        return t

    async def reqPositionsAsync(self):
        self.calls.append("positions")
        contract = stock("BHP", "SMART", "USD")
        return [
            NS(account=a, contract=contract, position=4, avgCost=80.0)
            for a in self.accounts
        ]

    async def reqAllOpenOrdersAsync(self):
        self.calls.append("all_visible_orders")
        return []

    async def reqExecutionsAsync(self, filter):
        self.calls.append("executions:" + filter.acctCode)
        return []

    def cancelMktData(self, contract):
        self.calls.append("unsubscribe_quote")

    def disconnect(self):
        self.calls.append("disconnect")
        self.connected = False


def stock(symbol, exchange, currency):
    return NS(
        symbol=symbol,
        exchange=exchange,
        currency=currency,
        primaryExchange="NYSE",
        secType="STK",
        conId=hash(symbol) % 100000,
    )


def test_readiness_waits_for_data_tick_size_and_checks(monkeypatch):
    sequence = iter(
        [
            dict(quote_checks_pass=False, min_tick=None),
            dict(quote_checks_pass=True, min_tick=None),
            dict(quote_checks_pass=True, min_tick=0.01),
        ]
    )
    monkeypatch.setattr(
        adapter, "quote_observation", lambda *args, **kwargs: next(sequence)
    )

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(adapter.asyncio, "sleep", no_sleep)
    ticker = NS(contract=NS(conId=1))
    asyncio.run(adapter.wait_for_live_quotes([ticker], {}, timeout=1))
    with pytest.raises(StopIteration):
        next(sequence)


def test_readiness_timeout_does_not_create_valid_quote(monkeypatch):
    calls = []

    def bad_quote(*args, **kwargs):
        calls.append(True)
        return dict(quote_checks_pass=False, min_tick=None)

    monkeypatch.setattr(adapter, "quote_observation", bad_quote)
    asyncio.run(adapter.wait_for_live_quotes([NS(contract=NS(conId=1))], {}, timeout=0))
    assert calls == [True]


def dependencies(monkeypatch, fake):
    monkeypatch.setattr(adapter, "_dependencies", lambda: (lambda: fake, stock, NS))


def test_both_accounts_readonly_no_order_mutation(monkeypatch):
    fake = ReadOnlyFake()
    dependencies(monkeypatch, fake)
    result = asyncio.run(adapter.collect_readonly(seconds=0, symbols=("BHP",)))
    assert set(result["accounts"]) == {"main", "crypto"}
    assert result["accounts"]["main"]["positions"][0]["quantity"] == "4"
    assert result["quotes"][0]["quote_checks_pass"]
    assert result["can_submit"] is False and result["reconciled"] is False
    assert result["request_failures"] == []
    assert fake.calls[-2:] == ["unsubscribe_quote", "disconnect"]
    assert not fake.connected


def test_watch_keeps_one_subscription_when_quotes_arrive_late(monkeypatch):
    fake = ReadOnlyFake()
    dependencies(monkeypatch, fake)
    req = fake.reqMktData
    tickers = []

    def subscribe(*args):
        ticker = req(*args)
        ticker.ask = float("nan")
        tickers.append(ticker)
        return ticker

    fake.reqMktData = subscribe

    async def run():
        async with aclosing(
            adapter.observe_readonly(symbols=("BHP",), books=("main",), interval=1)
        ) as stream:
            first = await anext(stream)
            assert not first["quotes"][0]["quote_checks_pass"]
            tickers[0].ask = 100.1
            fake.pendingTickersEvent.emit(tickers)
            second = await anext(stream)
            assert second["quotes"][0]["quote_checks_pass"]
            assert second["can_submit"] is False

    asyncio.run(run())
    assert len(tickers) == 1
    assert fake.calls.count("connect_readonly") == 1
    assert fake.calls.count("positions") == 2
    assert fake.calls[-2:] == ["unsubscribe_quote", "disconnect"]


def test_passive_watch_limit_respects_side_and_blockers():
    from comm_ls.execution.__main__ import _passive_preview_limit

    quote = dict(bid=100, ask=100.1, quote_checks_pass=True, min_tick=0.01)
    assert (
        _passive_preview_limit(dict(status="PREVIEW_ONLY", remaining=1), quote) == "100"
    )
    assert (
        _passive_preview_limit(dict(status="PREVIEW_ONLY", remaining=-1), quote)
        == "100.1"
    )
    assert (
        _passive_preview_limit(dict(status="MANUAL_ONLY", remaining=1), quote) is None
    )
    assert (
        _passive_preview_limit(
            dict(status="PREVIEW_ONLY", remaining=1), dict(quote, ask=100)
        )
        is None
    )


def test_billing_account_not_treated_as_trading_account(monkeypatch):
    fake = ReadOnlyFake()
    dependencies(monkeypatch, fake)
    result = asyncio.run(
        adapter.collect_readonly(seconds=0, symbols=(), books=("main",))
    )
    assert set(result["accounts"]) == {"main"}
    assert "executions:U17068182" not in fake.calls


def test_missing_account_disconnects_before_data_requests(monkeypatch):
    fake = ReadOnlyFake()
    fake.accounts = ["U17068182"]
    dependencies(monkeypatch, fake)
    with pytest.raises(ValueError, match="not accessible"):
        asyncio.run(adapter.collect_readonly(seconds=0))
    assert fake.calls == ["connect_readonly", "disconnect"]


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(client_id=0),
        dict(seconds=61),
        dict(books=("unknown",)),
        dict(symbols=("bad symbol",)),
    ],
)
def test_invalid_config_never_connects(monkeypatch, kwargs):
    fake = ReadOnlyFake()
    dependencies(monkeypatch, fake)
    with pytest.raises(ValueError):
        asyncio.run(adapter.collect_readonly(**kwargs))
    assert fake.calls == []


def test_order_request_timeout_never_claims_complete(monkeypatch):
    fake = ReadOnlyFake()

    async def timeout():
        raise TimeoutError("unavailable")

    fake.reqAllOpenOrdersAsync = timeout
    dependencies(monkeypatch, fake)
    result = asyncio.run(adapter.collect_readonly(seconds=0, symbols=()))
    assert result["request_failures"] == [
        dict(request="all_api_visible_open_orders", error="TimeoutError")
    ]
    assert result["reconciled"] is False
    assert fake.calls[-1] == "disconnect"


def test_unsubscribe_failure_still_disconnects(monkeypatch):
    fake = ReadOnlyFake()

    def fail(contract):
        raise ConnectionError("lost during cleanup")

    fake.cancelMktData = fail
    dependencies(monkeypatch, fake)
    with pytest.raises(ConnectionError):
        asyncio.run(adapter.collect_readonly(seconds=0, symbols=("BHP",)))
    assert not fake.connected
    assert fake.calls[-1] == "disconnect"


def test_brief_rounds_spread_display_only(tmp_path, monkeypatch, capsys):
    from comm_ls.execution.__main__ import main

    def observation(**kwargs):
        return dict(
            accounts={},
            visibility_warning="read-only",
            connected=True,
            request_failures=[],
            quotes=[
                dict(
                    symbol="SPY",
                    bid=100.0,
                    ask=100.1,
                    last=100.0,
                    spread_bps=0.8149848548655835,
                    quote_reasons=[],
                ),
                dict(
                    symbol="FSUGY",
                    bid=None,
                    ask=None,
                    last=None,
                    spread_bps=None,
                    quote_reasons=["MISSING_QUOTE"],
                ),
            ],
        )

    monkeypatch.setattr(adapter, "inspect_readonly", observation)
    monkeypatch.setattr(
        "sys.argv",
        [
            "executor",
            "--state",
            str(tmp_path / "state.sqlite3"),
            "inspect-ib",
            "--brief",
        ],
    )
    main()
    output = capsys.readouterr().out
    assert "0.8 " in output
    assert "0.8149848548655835" not in output
    assert observation()["quotes"][0]["spread_bps"] == 0.8149848548655835
    assert "FSUGY" in output and "MISSING_QUOTE" in output
