"""Bounded read-only IB observation. No order submission/management methods.

Account/order snapshots are observations, not an atomic execution-ready state.
Connection helpers and requests are intentionally restricted to localhost and a
nonzero API client ID (client 0 can bind manual orders).
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone

from .planner import BOOKS


def _dependencies():
    # Import inside a running asyncio loop for Python3.13/eventkit compatibility.
    from ib_insync import IB, ExecutionFilter, Stock

    return IB, Stock, ExecutionFilter


def _now():
    return datetime.now(timezone.utc)


def _finite(value, *, positive=False):
    try:
        out = float(value)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(out) or (positive and out <= 0):
        return None
    return out


def quote_observation(ticker, sides: dict, *, now: datetime) -> dict:
    """Quote receive times belong to each PRICE side, not ticker's last update."""
    bid = _finite(ticker.bid, positive=True)
    ask = _finite(ticker.ask, positive=True)
    bid_size = _finite(ticker.bidSize, positive=True)
    ask_size = _finite(ticker.askSize, positive=True)
    ages = {k: (now - v).total_seconds() for k, v in sides.items()}
    reasons = []
    if ticker.marketDataType != 1:
        reasons.append("NOT_REALTIME")
    if bid is None or ask is None or bid_size is None or ask_size is None:
        reasons.append("MISSING_VALID_BID_ASK_OR_SIZE")
    if any(k not in ages or not 0 <= ages[k] <= 10 for k in ("bid", "ask")):
        reasons.append("MISSING_OR_STALE_SIDE_TIMESTAMP")
    spread_bps = None
    if bid is not None and ask is not None:
        if bid > ask:
            reasons.append("CROSSED_QUOTE")
        else:
            spread_bps = (ask - bid) / ((ask + bid) / 2) * 10000
            if spread_bps > 75:
                reasons.append("WIDE_SPREAD")
    halted = _finite(ticker.halted)
    if halted is not None and halted > 0:
        reasons.append("HALTED")
    contract = ticker.contract
    return dict(
        symbol=contract.symbol,
        con_id=contract.conId,
        primary_exchange=contract.primaryExchange,
        currency=contract.currency,
        market_data_type=ticker.marketDataType,
        min_tick=_finite(getattr(ticker, "minTick", None), positive=True),
        bid=bid,
        ask=ask,
        bid_size=bid_size,
        ask_size=ask_size,
        last=_finite(ticker.last, positive=True),
        open=_finite(getattr(ticker, "open", None), positive=True),
        last_received_at=sides["last"].isoformat() if "last" in sides else None,
        open_received_at=sides["open"].isoformat() if "open" in sides else None,
        previous_close=_finite(ticker.close, positive=True),
        bid_received_at=sides.get("bid").isoformat() if "bid" in sides else None,
        ask_received_at=sides.get("ask").isoformat() if "ask" in sides else None,
        spread_bps=spread_bps,
        halted=halted,
        quote_checks_pass=not reasons,
        quote_reasons=reasons,
    )


async def wait_for_live_quotes(tickers, received, *, timeout):
    """Bounded subscription readiness, with unchanged quote safety checks."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        now = _now()
        quotes = [
            quote_observation(t, received.get(t.contract.conId, {}), now=now)
            for t in tickers
        ]
        if (
            quotes
            and all(
                q["quote_checks_pass"] and q["min_tick"] is not None for q in quotes
            )
            or asyncio.get_running_loop().time() >= deadline
        ):
            return
        await asyncio.sleep(0.1)


async def observe_readonly(
    *,
    port: int = 4001,
    client_id: int = 73,
    seconds: float = 12,
    timeout: float = 8,
    symbols: tuple[str, ...] = ("SPY", "XLE", "XME", "BHP", "MSTR"),
    books: tuple[str, ...] = ("main", "crypto"),
    quote_wait_seconds: float | None = None,
    interval: float | None = None,
    progress=None,
):
    if interval is not None and not 1 <= interval <= 60:
        raise ValueError("Watch interval must be between 1 and 60 seconds")
    if client_id <= 0:
        raise ValueError(
            "Use a nonzero client ID; automatic manual-order binding is prohibited"
        )
    if not 1 <= port <= 65535 or not 0 <= seconds <= 60 or not 0 < timeout <= 30:
        raise ValueError("Invalid port or observation/request timeout")
    if quote_wait_seconds is not None and not 0 <= quote_wait_seconds <= 30:
        raise ValueError("Invalid quote readiness timeout")
    if not books or set(books) - BOOKS.keys():
        raise ValueError("Unknown book")
    symbols = tuple(dict.fromkeys(symbols))
    if len(symbols) > 50 or any(
        not s or not s.replace(".", "").replace("-", "").isalnum() or s != s.upper()
        for s in symbols
    ):
        raise ValueError("Invalid symbol list (max50)")
    IB, Stock, ExecutionFilter = _dependencies()
    ib = IB()
    tickers = []
    received = {}
    messages = []
    failures = []

    def announce(message):
        if progress is not None:
            progress(message)

    started = _now()

    def error(req_id, code, message, contract):
        messages.append(
            dict(
                req_id=req_id,
                code=code,
                message=message,
                symbol=getattr(contract, "symbol", None),
            )
        )

    def on_ticks(updated):
        for ticker in updated:
            times = received.setdefault(ticker.contract.conId, {})
            for tick in ticker.ticks:
                # Size/last/close updates must not refresh bid/ask PRICE age.
                if tick.tickType in (1, 66):
                    times["bid"] = _now()
                elif tick.tickType in (2, 67):
                    times["ask"] = _now()
                elif tick.tickType == 4:
                    times["last"] = _now()
                elif tick.tickType == 14:
                    times["open"] = _now()

    async def request(name, awaitable):
        try:
            return await asyncio.wait_for(awaitable, timeout=timeout)
        except (TimeoutError, ConnectionError) as exc:
            failures.append(dict(request=name, error=type(exc).__name__))
            return None

    ib.errorEvent += error
    ib.pendingTickersEvent += on_ticks
    try:
        announce(f"Connecting read-only to TWS port={port} client_id={client_id}")
        await ib.connectAsync(
            "127.0.0.1", port, clientId=client_id, readonly=True, timeout=timeout
        )
        managed = ib.managedAccounts()
        accounts = {book: BOOKS[book][1] for book in books}
        missing = set(accounts.values()) - set(managed)
        if missing:
            raise ValueError(f"Requested account not accessible: {sorted(missing)}")
        server_time = await request("server_time", ib.reqCurrentTimeAsync())
        ib.reqMarketDataType(1)
        announce(f"Connected; qualifying {len(symbols)} symbols for {', '.join(books)}")
        for symbol in symbols:
            contracts = await request(
                f"qualify:{symbol}",
                ib.qualifyContractsAsync(Stock(symbol, "SMART", "USD")),
            )
            if not contracts or len(contracts) != 1:
                failures.append(
                    dict(request=f"qualify:{symbol}", error="ContractUnresolved")
                )
                continue
            tickers.append(ib.reqMktData(contracts[0], "", False, False))
        announce(
            f"Subscribed to {len(tickers)}/{len(symbols)} symbols; waiting for live quotes"
        )
        if interval is None:
            if quote_wait_seconds is None:
                await asyncio.sleep(seconds)
            else:
                await wait_for_live_quotes(
                    tickers, received, timeout=quote_wait_seconds
                )
        setup_failures = failures.copy()
        while True:
            failures = setup_failures.copy()
            # These requests return independently and can race with manual trading.
            # Their completion is NOT a proof of globally complete/atomic state.
            positions = await request("positions", ib.reqPositionsAsync())
            orders = await request(
                "all_api_visible_open_orders", ib.reqAllOpenOrdersAsync()
            )
            executions = {}
            for book, account in accounts.items():
                executions[book] = await request(
                    f"executions:{book}",
                    ib.reqExecutionsAsync(ExecutionFilter(acctCode=account)),
                )
            end = _now()
            result = dict(
                mode="IB_READ_ONLY_OBSERVATION",
                can_submit=False,
                reconciled=False,
                started_at=started.isoformat(),
                observed_at=end.isoformat(),
                server_time=server_time.isoformat() if server_time else None,
                connected=ib.isConnected(),
                managed_accounts=managed,
                visibility_warning="API-visible orders/executions only; not an atomic or full-history snapshot. "
                "Manual-order visibility and daily statement reconciliation still required.",
                request_failures=failures.copy(),
                api_messages=messages.copy(),
                quotes=[
                    quote_observation(t, received.get(t.contract.conId, {}), now=end)
                    for t in tickers
                ],
                accounts={},
            )
            for book, account in accounts.items():
                result["accounts"][book] = dict(
                    account=account,
                    positions=[
                        dict(
                            symbol=p.contract.symbol,
                            con_id=p.contract.conId,
                            security_type=p.contract.secType,
                            currency=p.contract.currency,
                            quantity=str(p.position),
                            average_cost=p.avgCost,
                        )
                        for p in positions or []
                        if p.account == account
                    ],
                    open_orders=[
                        dict(
                            account=account,
                            symbol=t.contract.symbol,
                            con_id=t.contract.conId,
                            order_id=t.order.orderId,
                            perm_id=t.order.permId,
                            client_id=t.order.clientId,
                            order_ref=t.order.orderRef,
                            action=t.order.action,
                            total_quantity=str(t.order.totalQuantity),
                            filled=str(t.orderStatus.filled),
                            remaining=str(t.orderStatus.remaining),
                            limit_price=_finite(t.order.lmtPrice, positive=True),
                            order_type=t.order.orderType,
                            status=t.orderStatus.status,
                        )
                        for t in orders or []
                        if t.order.account == account
                    ],
                    executions=[
                        dict(
                            account=account,
                            symbol=f.contract.symbol,
                            con_id=f.contract.conId,
                            exec_id=f.execution.execId,
                            order_id=f.execution.orderId,
                            perm_id=f.execution.permId,
                            order_ref=getattr(f.execution, "orderRef", ""),
                            side=f.execution.side,
                            shares=str(f.execution.shares),
                            price=f.execution.price,
                            at=f.execution.time.isoformat(),
                        )
                        for f in executions[book] or []
                        if f.execution.acctNumber == account
                    ],
                )
            yield result
            if interval is None or not ib.isConnected():
                break
            messages.clear()
            await asyncio.sleep(interval)
    finally:
        try:
            for ticker in tickers:
                if ib.isConnected():
                    ib.cancelMktData(ticker.contract)  # quotes, NOT trading orders
        finally:
            ib.disconnect()


async def collect_readonly(**kwargs) -> dict:
    """One observation; close the market data subscription before returning."""
    from contextlib import aclosing

    async with aclosing(observe_readonly(**kwargs)) as observations:
        return await anext(observations)


def inspect_readonly(**kwargs) -> dict:
    """CLI-safe synchronous entry point; no broker orders can be submitted here."""
    return asyncio.run(collect_readonly(**kwargs))
