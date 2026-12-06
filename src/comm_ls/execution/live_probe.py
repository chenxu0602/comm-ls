"""Explicitly approved ONE-share Crypto broker lifecycle probe, NOT executor.

Only an existing COIN/MSTR short can be covered. No batches, repricing, short
entry, hedges or automatic retries. A pending cancellation is never success.
The CLI never calls this module from a daily targets watcher.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

from .live_test_gate import ACCOUNT, build_draft, validate_draft, validate_probe_port
from .planner import number, shares, validate_quantity


CLIENT_ID = 75
QUOTE_WAIT_SECONDS = 8
QUOTE_DIAGNOSTICS_LIMIT = 80
TERMINAL = {"CANCELLED", "FILLED", "REJECTED"}


def now_utc():
    return datetime.now(timezone.utc)


def confirmation(payload):
    return f"LIVE {ACCOUNT} BUY 1 {payload['symbol']} LIMIT {payload['limit_price']}"


class ProbeStore:
    def __init__(self, journal):
        self.journal = journal
        self.db = journal.db
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS live_probes (
            intent_id TEXT PRIMARY KEY, account TEXT NOT NULL, payload TEXT NOT NULL,
            digest TEXT NOT NULL, state TEXT NOT NULL, order_id INTEGER NOT NULL,
            order_ref TEXT NOT NULL, filled INTEGER NOT NULL DEFAULT 0);
          CREATE UNIQUE INDEX IF NOT EXISTS one_unresolved_live_probe
            ON live_probes(account) WHERE state NOT IN ('CANCELLED','FILLED','REJECTED');
        """)
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(live_probes)")}
        if "broker_port" not in columns:
            # Existing attempts used the original fixed Gateway4001 adapter.
            self.db.execute(
                "ALTER TABLE live_probes ADD COLUMN broker_port INTEGER NOT NULL DEFAULT 4001"
            )
        self.db.commit()

    def ensure_new(self, intent_id):
        previous = self.db.execute(
            "SELECT state FROM live_probes WHERE intent_id=?", (intent_id,)
        ).fetchone()
        if previous:
            raise ValueError(
                f"Intent already attempted (state={previous[0]}); never resend this ID. "
                "If unresolved, use recover-crypto-test; otherwise prepare a NEW draft and approve again."
            )
        unresolved = self.db.execute(
            "SELECT intent_id,state FROM live_probes WHERE account=? "
            "AND state NOT IN ('CANCELLED','FILLED','REJECTED')",
            (ACCOUNT,),
        ).fetchone()
        if unresolved:
            raise ValueError(
                f"Unresolved probe {unresolved[0]} (state={unresolved[1]}); "
                "use recover-crypto-test and inspect Gateway before another attempt."
            )

    def reserve(self, draft, order_id):
        p = draft["payload"]
        ref = "clstest-" + p["intent_id"]
        try:
            self.db.execute("BEGIN IMMEDIATE")
            self.ensure_new(p["intent_id"])
            if not self.journal.paused("crypto"):
                raise ValueError(
                    "Pause Crypto execution before a standalone live probe"
                )
            self.db.execute(
                "INSERT INTO live_probes(intent_id,account,payload,digest,state,order_id,order_ref,broker_port) VALUES (?,?,?,?,'SEND_PENDING',?,?,?)",
                (
                    p["intent_id"],
                    ACCOUNT,
                    json.dumps(p, sort_keys=True),
                    draft["digest"],
                    order_id,
                    ref,
                    validate_probe_port(p.get("broker_port", 4001)),
                ),
            )
            self.journal._event(
                "crypto",
                "LIVE_PROBE_SEND_PENDING",
                dict(
                    intent_id=p["intent_id"],
                    order_id=order_id,
                    order_ref=ref,
                    digest=draft["digest"],
                    broker_port=p.get("broker_port", 4001),
                ),
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return ref

    def get(self, intent_id):
        row = self.db.execute(
            "SELECT payload,state,order_id,order_ref,filled,broker_port FROM live_probes WHERE intent_id=?",
            (intent_id,),
        ).fetchone()
        if row is None:
            raise ValueError("No submitted probe with this intent ID")
        return dict(
            payload=json.loads(row[0]),
            state=row[1],
            order_id=row[2],
            order_ref=row[3],
            filled=row[4],
            broker_port=row[5],
        )

    def update(self, intent_id, state, result):
        if state not in TERMINAL | {"SEND_PENDING", "CANCEL_PENDING", "UNKNOWN"}:
            raise ValueError("Invalid probe state")
        old = self.get(intent_id)
        filled = shares(result.get("filled", old["filled"]))
        if not old["filled"] <= filled <= 1:
            raise ValueError("Probe overfill/fill regression: manual review required")
        with self.db:
            self.db.execute(
                "UPDATE live_probes SET state=?,filled=? WHERE intent_id=?",
                (state, filled, intent_id),
            )
            self.journal._event(
                "crypto",
                "LIVE_PROBE_" + state,
                dict(intent_id=intent_id, result=result, at=now_utc().isoformat()),
            )


async def submit_and_cancel(
    draft,
    *,
    store,
    transport,
    digest_confirmation,
    text_confirmation,
    accept_fill_risk=False,
    exclusive_account_control=False,
    clock=now_utc,
):
    """One attempt only. Caller/operator must explicitly enable Gateway writes."""
    p = validate_draft(draft, now=clock())
    if getattr(transport, "port", 4001) != p.get("broker_port", 4001):
        raise ValueError(
            "Broker port differs from approved draft; prepare/approve again"
        )
    if (
        digest_confirmation != draft["digest"]
        or text_confirmation != confirmation(p)
        or not accept_fill_risk
        or not exclusive_account_control
    ):
        raise ValueError(
            "Exact hash, order confirmation and both risk acknowledgements required"
        )
    if not store.journal.paused("crypto"):
        raise ValueError("Crypto must remain paused for isolated test")
    store.ensure_new(p["intent_id"])
    # All reads complete on the same broker connection before reserving/sending.
    await transport.preflight(p)
    validate_draft(draft, now=clock())
    order_id = transport.next_order_id()
    if type(order_id) is not int or order_id <= 0:
        raise ValueError("Invalid broker order ID")
    ref = store.reserve(draft, order_id)
    try:
        transport.place(p, order_id=order_id, order_ref=ref)
        # Waiting for acceptance is bounded, not a promise of no fill.
        first = await transport.observe(
            p, order_id=order_id, order_ref=ref, wait_seconds=3
        )
        if first["state"] in TERMINAL:
            result = first
        else:
            store.update(p["intent_id"], "CANCEL_PENDING", first)
            transport.cancel_owned(p, order_id=order_id, order_ref=ref)
            result = await transport.observe(
                p, order_id=order_id, order_ref=ref, wait_seconds=8, terminal_only=True
            )
        result = await transport.verify(
            p, order_id=order_id, order_ref=ref, observed=result
        )
        state = result["state"] if result["state"] in TERMINAL else "UNKNOWN"
        result = dict(result, state=state)
        store.update(p["intent_id"], state, result)
        return dict(
            intent_id=p["intent_id"],
            account=ACCOUNT,
            order_id=order_id,
            order_ref=ref,
            broker_port=p.get("broker_port", 4001),
            **result,
            needs_manual_review=state == "UNKNOWN",
        )
    except BaseException as exc:
        # KeyboardInterrupt, disconnect or timeout after send is UNKNOWN.
        # Do not resend and do not call a global cancel/flatten.
        store.update(p["intent_id"], "UNKNOWN", dict(error=type(exc).__name__))
        raise


async def recover_probe(intent_id, *, store, transport, cancel=False):
    """Read/recover own recorded IDs only. NEVER places or replaces an order."""
    row = store.get(intent_id)
    if getattr(transport, "port", 4001) != row["broker_port"]:
        raise ValueError(
            "Recovery must use the recorded broker port; no cross-endpoint cancellation"
        )
    p = row["payload"]
    # Recovery is permitted after draft expiry; it cannot authorize another send.
    result = await transport.observe(
        p, order_id=row["order_id"], order_ref=row["order_ref"], wait_seconds=2
    )
    if cancel and result["state"] not in TERMINAL:
        store.update(intent_id, "CANCEL_PENDING", result)
        transport.cancel_owned(p, order_id=row["order_id"], order_ref=row["order_ref"])
        result = await transport.observe(
            p,
            order_id=row["order_id"],
            order_ref=row["order_ref"],
            wait_seconds=8,
            terminal_only=True,
        )
    result = await transport.verify(
        p, order_id=row["order_id"], order_ref=row["order_ref"], observed=result
    )
    state = result["state"] if result["state"] in TERMINAL else "UNKNOWN"
    result = dict(result, state=state)
    store.update(intent_id, state, result)
    return dict(intent_id=intent_id, **result, needs_manual_review=state == "UNKNOWN")


class IBProbeTransport:
    """Local Gateway4001 or TWS7496, client75; exact Crypto scope only."""

    def __init__(self, *, port=4001):
        self.port = validate_probe_port(port)

    async def __aenter__(self):
        from ib_insync import IB

        self.ib = IB()
        self.trade = None
        self.ticker = None
        self.sides = {}
        self.quote_events = []
        self.quote_event_sides = {}
        self.quote_req_id = None
        self.quote_contract_id = None
        self.errors = []

        def error(req_id, code, message, contract):
            self.errors.append(dict(req_id=req_id, code=code, message=message))

        def ticks(updated):
            for t in updated:
                for tick in t.ticks:
                    self.quote_events.append(
                        dict(
                            req_id=self.quote_req_id,
                            con_id=t.contract.conId,
                            tick_type=tick.tickType,
                            price=getattr(tick, "price", None),
                            size=getattr(tick, "size", None),
                            received_at=now_utc().isoformat(),
                        )
                    )
                    self.quote_events[:] = self.quote_events[-QUOTE_DIAGNOSTICS_LIMIT:]
                    if tick.tickType == 1:
                        self.sides[t.contract.conId, "bid"] = now_utc()
                        self.quote_event_sides[t.contract.conId, "bid"] = now_utc()
                    elif tick.tickType == 2:
                        self.sides[t.contract.conId, "ask"] = now_utc()
                        self.quote_event_sides[t.contract.conId, "ask"] = now_utc()

        def ticker_update(ticker):
            # ib_insync updates Ticker fields in tickPrice/tickSize callbacks,
            # but pendingTickersEvent is coalesced per TCP packet and is not a
            # reliable per-side arrival callback. Observe individual Ticker
            # updates while retaining strict bid/ask age checks.
            self.capture_ticker_update(ticker)

        self._ticker_update_callback = ticker_update

        self.ib.errorEvent += error
        self.ib.pendingTickersEvent += ticks
        try:
            # readonly=True controls client initialization, not Gateway permissions.
            # The operator must separately uncheck Gateway Read-Only for a send.
            await self.ib.connectAsync(
                "127.0.0.1", self.port, clientId=CLIENT_ID, readonly=True, timeout=8
            )
            if ACCOUNT not in self.ib.managedAccounts():
                raise ValueError("Expected Crypto account unavailable")
        except BaseException:
            self.ib.disconnect()
            raise
        return self

    async def __aexit__(self, *args):
        try:
            if self.ticker is not None and self.ib.isConnected():
                self.ib.cancelMktData(self.ticker.contract)
        finally:
            self.ib.disconnect()

    async def _request(self, coroutine):
        return await asyncio.wait_for(coroutine, timeout=8)

    def quote_snapshot(self):
        from .ib_readonly import quote_observation

        return quote_observation(
            self.ticker,
            {
                side: t
                for (con_id, side), t in self.sides.items()
                if con_id == self.contract.conId
            },
            now=now_utc(),
        )

    def capture_ticker_update(self, ticker):
        """Track per-side quote freshness on each Ticker update event."""
        if ticker.contract.conId != self.quote_contract_id:
            return
        now = now_utc()
        for side, price, previous in (
            ("bid", ticker.bid, getattr(ticker, "prevBid", None)),
            ("ask", ticker.ask, getattr(ticker, "prevAsk", None)),
        ):
            if price is not None and price > 0 and price != previous:
                self.quote_event_sides[ticker.contract.conId, side] = now
        self.sides.update(self.quote_event_sides)

    async def wait_for_quote(self, *, timeout):
        # Subscription startup can be asynchronous. Wait for the SAME strict
        # live/size/side-age/spread checks; never substitute cached prices.
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            q = self.quote_snapshot()
            if (
                q["quote_checks_pass"]
                and q.get("min_tick") is not None
                or asyncio.get_running_loop().time() >= deadline
            ):
                return q
            await asyncio.sleep(0.1)

    async def preflight(self, p):
        from ib_insync import Stock

        contracts = await self._request(
            self.ib.qualifyContractsAsync(Stock(p["symbol"], "SMART", "USD"))
        )
        if len(contracts) != 1 or contracts[0].conId != p["con_id"]:
            raise ValueError("Qualified contract changed")
        self.contract = contracts[0]
        details = await self._request(self.ib.reqContractDetailsAsync(self.contract))
        if len(details) != 1:
            raise ValueError("Missing broker regular-hours calendar")
        sessions = details[0].liquidSessions()
        now = now_utc()
        future = [s.start for s in sessions if s.start > now]
        if (
            any(s.start <= now < s.end for s in sessions)
            or not future
            or min(future) - now <= timedelta(minutes=15)
        ):
            raise ValueError(
                "Initial lifecycle probe is outside RTH only, at least15min before next open"
            )
        self.ib.reqMarketDataType(1)
        self.ticker = self.ib.reqMktData(self.contract, "", False, False)
        self.quote_req_id = next(
            (
                req
                for req, ticker in self.ib.wrapper.reqId2Ticker.items()
                if ticker is self.ticker
            ),
            None,
        )
        self.quote_contract_id = self.contract.conId
        self.ticker.updateEvent += self._ticker_update_callback
        await self.wait_for_quote(timeout=QUOTE_WAIT_SECONDS)
        positions = await self._request(self.ib.reqPositionsAsync())
        orders = await self._request(self.ib.reqAllOpenOrdersAsync())
        q = self.quote_snapshot()  # Recheck freshness after inventory requests.
        end = now_utc()
        observation = dict(
            mode="IB_READ_ONLY_OBSERVATION",
            connected=self.ib.isConnected(),
            request_failures=[],
            observed_at=end.isoformat(),
            managed_accounts=self.ib.managedAccounts(),
            quotes=[q],
            accounts={
                "crypto": dict(
                    account=ACCOUNT,
                    positions=[
                        dict(
                            symbol=x.contract.symbol,
                            con_id=x.contract.conId,
                            security_type=x.contract.secType,
                            currency=x.contract.currency,
                            quantity=str(x.position),
                        )
                        for x in positions
                        if x.account == ACCOUNT
                    ],
                    open_orders=[{} for x in orders if x.order.account == ACCOUNT],
                )
            },
        )
        try:
            fresh = build_draft(
                observation, symbol=p["symbol"], now=end, port=self.port
            )["payload"]
        except ValueError as exc:
            quote_ticks = [
                e
                for e in self.quote_events
                if e["req_id"] == self.quote_req_id
                and e["con_id"] == self.quote_contract_id
            ]
            raise ValueError(
                f"{exc}; quote_req_id={self.quote_req_id}; "
                f"quote_ticks={json.dumps(quote_ticks)}; "
                f"preflight_api_messages={json.dumps(self.errors)}"
            ) from exc
        if fresh["expected_position"] != p["expected_position"]:
            raise ValueError("Crypto position changed after preparation")
        limit = number(p["limit_price"])
        if (
            not number(fresh["bid"]) * number(".99")
            <= limit
            <= number(fresh["ask"]) * number("1.0025")
        ):
            raise ValueError(
                "Approved limit outside fresh price collar; prepare/approve again"
            )
        if limit % number(fresh["min_tick"]) != 0:
            raise ValueError("Limit violates latest broker tick")

    def next_order_id(self):
        return self.ib.client.getReqId()

    def place(self, p, *, order_id, order_ref):
        from ib_insync import LimitOrder

        if (
            p["account"] != ACCOUNT
            or type(p["quantity"]) is not int
            or p["quantity"] != 1
            or p["action"] != "BUY"
            or p["symbol"] not in {"COIN", "MSTR"}
            or p["order_type"] != "LMT"
            or p["outside_rth"] is not False
            or p["tif"] != "DAY"
            or p["currency"] != "USD"
            or self.contract.conId != p["con_id"]
            or self.contract.symbol != p["symbol"]
            or self.contract.secType != "STK"
            or self.contract.currency != "USD"
            or not 0 < number(p["limit_price"]) <= 1000
            or type(order_id) is not int
            or order_id <= 0
            or order_ref != "clstest-" + p["intent_id"]
        ):
            raise ValueError("Restricted probe scope violation")
        order = LimitOrder(
            "BUY",
            1,
            float(number(p["limit_price"])),
            account=ACCOUNT,
            orderId=order_id,
            orderRef=order_ref,
            tif="DAY",
            outsideRth=False,
            transmit=True,
        )
        validate_quantity(1, action=order.action, quantity=order.totalQuantity)
        self.trade = self.ib.placeOrder(self.contract, order)

    def _owned(self, p, order_id, order_ref):
        trades = [
            t
            for t in self.ib.trades()
            if t.order.clientId == CLIENT_ID
            and t.order.orderId == order_id
            and t.order.orderRef == order_ref
            and t.order.account == ACCOUNT
            and t.contract.conId == p["con_id"]
        ]
        if len(trades) != 1:
            return None
        return trades[0]

    def cancel_owned(self, p, *, order_id, order_ref):
        trade = self._owned(p, order_id, order_ref)
        if trade is None:
            raise ValueError(
                "Cannot identify exact owned order; inspect Gateway manually"
            )
        o = trade.order
        validate_quantity(1, action=o.action, quantity=o.totalQuantity)
        if (
            o.orderType != "LMT"
            or number(o.lmtPrice) != number(p["limit_price"])
            or o.outsideRth
            or o.tif != "DAY"
        ):
            raise ValueError("Order changed manually; not overwriting or cancelling it")
        if trade.orderStatus.status == "Inactive":
            raise ValueError(
                "Inactive without verified rejection; manual review required"
            )
        if trade.orderStatus.status in {"Filled", "Cancelled"}:
            return  # A fill/cancel callback may arrive between observe and cancel.
        if trade.orderStatus.status == "ApiCancelled":
            # This is only a local/API orderStatus observation. It is not proof
            # that the order has disappeared from an independent account-wide
            # open-order snapshot (a live TWS test exposed this discrepancy).
            return
        self.ib.cancelOrder(o)

    async def observe(
        self, p, *, order_id, order_ref, wait_seconds, terminal_only=False
    ):
        await self._request(self.ib.reqAllOpenOrdersAsync())
        deadline = asyncio.get_running_loop().time() + wait_seconds
        while True:
            trade = self._owned(p, order_id, order_ref)
            errors = [e for e in self.errors if e["req_id"] == order_id]
            rejected = any(
                e["code"] == 201
                or (e["code"] == 321 and "read-only" in e["message"].lower())
                for e in errors
            )
            filled = shares(trade.orderStatus.filled) if trade is not None else 0
            status = trade.orderStatus.status if trade is not None else "UNKNOWN"
            if filled == 1 or status == "Filled":
                state = "FILLED"
            elif rejected:
                # ib_insync maps some broker validation rejections to Cancelled.
                # A validation rejection is not evidence of a successful cancel.
                state = "REJECTED"
            elif status == "Cancelled":
                state = "CANCELLED"
            elif status == "ApiCancelled":
                state = "CANCEL_PENDING"
            elif status in {"Submitted", "PreSubmitted"}:
                state = "ACKNOWLEDGED"
            else:
                state = "UNKNOWN"
            if (
                state in TERMINAL
                or (not terminal_only and state == "ACKNOWLEDGED")
                or asyncio.get_running_loop().time() >= deadline
            ):
                return dict(
                    state=state, filled=filled, broker_status=status, errors=errors
                )
            await asyncio.sleep(0.1)

    async def independent_snapshot(self, p, *, order_id, order_ref):
        """Fresh read-only account-wide check on a separate API client.

        The submitting client's local Trade cache can report ApiCancelled while
        the order is still visible as Submitted in TWS. Therefore cancellation
        is reconciled through a separate read-only connection, not that cache.
        """
        from ib_insync import ExecutionFilter
        from ib_insync import IB

        ib = IB()
        try:
            await ib.connectAsync(
                "127.0.0.1", self.port, clientId=73, readonly=True, timeout=8
            )
            if ACCOUNT not in ib.managedAccounts():
                raise ValueError("Crypto account missing from independent observer")
            fills = await asyncio.wait_for(
                ib.reqExecutionsAsync(ExecutionFilter(acctCode=ACCOUNT)), timeout=8
            )
            positions = await asyncio.wait_for(ib.reqPositionsAsync(), timeout=8)
            orders = await asyncio.wait_for(ib.reqAllOpenOrdersAsync(), timeout=8)
            # Re-request orders after a short settle interval to avoid treating
            # one transient/partial API snapshot as verified cancellation.
            await asyncio.sleep(0.5)
            orders_second = await asyncio.wait_for(
                ib.reqAllOpenOrdersAsync(), timeout=8
            )
            return fills, positions, orders, orders_second
        finally:
            ib.disconnect()

    async def verify(self, p, *, order_id, order_ref, observed):
        fills, positions, orders, orders_second = await self.independent_snapshot(
            p, order_id=order_id, order_ref=order_ref
        )
        executions = {
            f.execution.execId: f
            for f in fills
            if f.execution.acctNumber == ACCOUNT
            and f.execution.clientId == CLIENT_ID
            and f.execution.orderId == order_id
            and f.execution.orderRef == order_ref
            and f.contract.conId == p["con_id"]
        }
        qty = sum(shares(f.execution.shares) for f in executions.values())
        if qty not in {0, 1} or any(
            f.execution.side != "BOT" or shares(f.execution.shares) <= 0
            for f in executions.values()
        ):
            raise ValueError("Unexpected probe executions; manual review")
        current = sum(
            shares(x.position)
            for x in positions
            if x.account == ACCOUNT and x.contract.conId == p["con_id"]
        )
        def is_open(trade):
            return (
                trade.order.account == ACCOUNT
                and trade.order.clientId == CLIENT_ID
                and trade.order.orderId == order_id
                and trade.order.orderRef == order_ref
                and trade.contract.conId == p["con_id"]
            )

        still_open = any(is_open(t) for t in orders) or any(
            is_open(t) for t in orders_second
        )
        observed_status = observed.get("broker_status")
        if qty == 1:
            state = "FILLED"
        elif (
            not still_open
            and qty == 0
            and current == p["expected_position"]
            and observed_status in {"Cancelled", "ApiCancelled"}
        ):
            # ApiCancelled is accepted only when two fresh account-wide
            # snapshots also show no order and position/executions reconcile.
            state = "CANCELLED"
        elif observed["state"] == "REJECTED" and not still_open and qty == 0:
            state = "REJECTED"
        else:
            state = "UNKNOWN"
        if (
            current != p["expected_position"] + qty
            or still_open
            or qty < observed["filled"]
            or (state == "FILLED" and qty != 1)
        ):
            state = "UNKNOWN"
        return dict(
            **{k: v for k, v in observed.items() if k not in {"state", "filled"}},
            state=state,
            filled=qty,
            current_position=current,
            still_api_visible_open=still_open,
            exec_ids=list(executions),
            warning="Verify Gateway manually if UNKNOWN. No automatic resend or flatten.",
        )
