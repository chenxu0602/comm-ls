"""Explicit single-stock live submission from a formal daily package."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import aclosing
from datetime import datetime, time, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from zoneinfo import ZoneInfo

from .approval import approval_digest, request_large_order_approval
from .ib_readonly import collect_readonly, observe_readonly
from .hedge_preview import inventory_strategy_fallback, load_xme_legs, xme_scenarios
from .live_display import LiveDisplay, inventory_rows
from .planner import (
    MANUAL_ONLY_INSTRUMENTS,
    load_package,
    number,
    plan,
    utc,
    validate_quantity,
)


class UncertainSubmission(ValueError):
    """A broker write was attempted but its outcome is not trustworthy."""


REGULAR_OPEN_ET = time(9, 30)
REGULAR_CLOSE_ET = time(16)


def order_reference(package, symbol):
    key = f"{package.account}:{package.day}:{symbol}"
    return "clsd-" + hashlib.sha256(key.encode()).hexdigest()[:24]


def attempt_exists(journal, package, symbol):
    if not journal.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_submissions'"
    ).fetchone():
        return False
    return bool(
        journal.db.execute(
            "SELECT 1 FROM daily_submissions WHERE order_ref=?",
            (order_reference(package, symbol),),
        ).fetchone()
    )


def live_candidate(package, observation, symbol, *, now, paused):
    if paused or not observation["connected"] or observation["request_failures"]:
        raise ValueError("Paused or incomplete IB observation")
    account = observation["accounts"][package.book]
    positions, orders, quotes = {}, [], {}
    for p in account["positions"]:
        if p["symbol"] in positions:
            raise ValueError("Duplicate symbol in broker inventory")
        positions[p["symbol"]] = p["quantity"]
    for o in account["open_orders"]:
        direction = {"BUY": 1, "SELL": -1}.get(o["action"])
        if direction is None:
            raise ValueError("Unknown working order direction")
        orders.append(
            dict(
                id=str(o["perm_id"] or f"{o['client_id']}:{o['order_id']}"),
                symbol=o["symbol"],
                account=o["account"],
                remaining_signed=str(direction * number(o["remaining"])),
            )
        )
    for q in observation["quotes"]:
        if q["quote_checks_pass"] and q["bid_received_at"] and q["ask_received_at"]:
            quotes[q["symbol"]] = dict(
                bid=q["bid"],
                ask=q["ask"],
                data_type="live",
                as_of=min(q["bid_received_at"], q["ask_received_at"]),
            )
    rows = plan(
        package,
        dict(
            account=account["account"],
            session_date=package.day,
            as_of=observation["observed_at"],
            complete=True,
            session_open=True,
            positions=positions,
            open_orders=orders,
            quotes=quotes,
        ),
        now=now,
    )
    row = next(r for r in rows if r["symbol"] == symbol)
    if row["status"] not in {"PREVIEW_ONLY", "REQUIRES_HUMAN_CONFIRMATION"}:
        raise ValueError(f"{symbol}: {row['status']}")
    if any(r["status"] == "MANUAL_RECONCILIATION" for r in rows):
        raise ValueError("Account requires manual reconciliation")
    q = next(q for q in observation["quotes"] if q["symbol"] == symbol)
    signed = row["remaining"]
    bid, ask, tick = map(number, (q["bid"], q["ask"], q["min_tick"]))
    limit = bid if signed > 0 else ask
    if (
        tick <= 0
        or bid >= ask
        or limit % tick
        or not q["con_id"]
        or q["currency"] != "USD"
    ):
        raise ValueError("Invalid passive quote or contract")
    intent = next(i for i in package.intents if i.symbol == symbol)
    boundary = intent.previous_close * (
        Decimal("1.0025") if signed > 0 else Decimal("0.9975")
    )
    outside = limit > boundary if signed > 0 else limit < boundary
    if outside:
        current, target = row["current"], row["desired"]
        reducing = current * target >= 0 and abs(target) < abs(current)
        if not reducing:
            raise ValueError(
                "Passive limit is outside the adverse 25 bps prior-close collar"
            )
        # Rest on the safe side of the collar, never cross to chase a reduction.
        rounding = ROUND_FLOOR if signed > 0 else ROUND_CEILING
        limit = (boundary / tick).to_integral_value(rounding=rounding) * tick
        if limit <= 0:
            raise ValueError("No positive tick inside the price collar")
    return dict(
        account=package.account,
        symbol=symbol,
        con_id=q["con_id"],
        current=row["current"],
        action="BUY" if signed > 0 else "SELL",
        quantity=abs(signed),
        signed=signed,
        limit_price=str(limit),
        limit_at_collar=outside,
        notional_usd=str(
            max(abs(intent.child), abs(signed))
            * max(limit, number(row["notional_usd"]) / abs(signed))
        ),
        quote_at=quotes[symbol]["as_of"],
    ), positions


def check_live_window(package, now, sessions):
    ny = now.astimezone(ZoneInfo("America/New_York"))
    if (
        ny.date().isoformat() != package.day
        or ny.weekday() >= 5
        or not REGULAR_OPEN_ET <= ny.time() < REGULAR_CLOSE_ET
        or not any(s.start <= now < s.end for s in sessions)
    ):
        raise ValueError("Submission requires an active IB regular trading session")


def reserve(journal, package, candidate):
    """A reservation survives a crash; an ambiguous send is never retried."""
    ref = order_reference(package, candidate["symbol"])
    with journal.db:
        journal.db.execute("""
            CREATE TABLE IF NOT EXISTS daily_submissions (
                order_ref TEXT PRIMARY KEY, payload TEXT NOT NULL)
        """)
        cursor = journal.db.execute(
            "INSERT OR IGNORE INTO daily_submissions VALUES (?,?)",
            (ref, json.dumps(candidate, sort_keys=True)),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"Already attempted: {ref}; inspect TWS, no resend")
    return ref


async def submit_daily_stock(
    journal, package, directory, *, symbol, port, confirm, display=None
):
    from ib_insync import IB, LimitOrder, Stock

    if confirm != f"LIVE {package.account} {package.day} {symbol}":
        raise ValueError(
            "Confirmation must exactly match live account, date and symbol"
        )
    if journal.paused(package.book):
        raise ValueError("Book is paused")
    if not any(
        i.symbol == symbol and i.kind == "stock" and i.child for i in package.intents
    ):
        raise ValueError(
            "Only a nonzero stock child from the formal package can be submitted"
        )
    observer_id, writer_id = (81, 82) if package.book == "main" else (83, 84)
    ib = IB()

    async def fresh():
        data = await collect_readonly(
            port=port,
            client_id=observer_id,
            books=(package.book,),
            symbols=(symbol,),
            seconds=0,
            quote_wait_seconds=8,
        )
        return live_candidate(
            package,
            data,
            symbol,
            now=datetime.now(timezone.utc),
            paused=journal.paused(package.book),
        )

    async def request(operation):
        return await asyncio.wait_for(operation, timeout=8)

    try:
        await ib.connectAsync(
            "127.0.0.1", port, clientId=writer_id, readonly=False, timeout=8
        )
        if package.account not in ib.managedAccounts():
            raise ValueError("Writer cannot access approved account")
        details = await request(
            ib.reqContractDetailsAsync(Stock(symbol, "SMART", "USD"))
        )
        if len(details) != 1:
            raise ValueError("Ambiguous IB contract")
        detail = details[0]
        contract = detail.contract
        sessions = detail.liquidSessions()
        check_live_window(package, datetime.now(timezone.utc), sessions)
        candidate, positions = await fresh()
        if number(candidate["notional_usd"]) > 1000:
            approved = await asyncio.to_thread(
                request_large_order_approval,
                package_digest=package.digest,
                order=candidate,
            )
            if not approved["approved"]:
                raise ValueError("Large order not approved")
            candidate, positions = await fresh()
            if approved["digest"] != approval_digest(
                package_digest=package.digest, order=candidate
            ):
                raise ValueError("Order changed after approval; nothing sent")
        if (
            contract.conId != candidate["con_id"]
            or contract.secType != "STK"
            or contract.currency != "USD"
        ):
            raise ValueError("Writer contract does not match quote")
        live_positions = await request(ib.reqPositionsAsync())
        live_orders = await request(ib.reqAllOpenOrdersAsync())
        current = [
            p
            for p in live_positions
            if p.account == package.account and p.contract.symbol == symbol
        ]
        if len(current) > 1 or (
            current and current[0].contract.conId != candidate["con_id"]
        ):
            raise ValueError("Writer sees ambiguous stock inventory")
        if (number(current[0].position) if current else 0) != number(
            positions.get(symbol, 0)
        ):
            raise ValueError("Position moved after planning; nothing sent")
        if any(
            t.order.account == package.account and t.contract.symbol == symbol
            for t in live_orders
        ):
            raise ValueError("Working order already exists; nothing sent")
        if (
            load_package(directory, book=package.book, day=package.day).digest
            != package.digest
        ):
            raise ValueError("Package changed; nothing sent")
        now = datetime.now(timezone.utc)
        check_live_window(package, now, sessions)
        if (
            not ib.isConnected()
            or journal.paused(package.book)
            or not (0 <= (now - utc(candidate["quote_at"])).total_seconds() <= 10)
        ):
            raise ValueError("Disconnected, paused or quote expired; nothing sent")
        ref = reserve(journal, package, candidate)
        order = LimitOrder(
            candidate["action"],
            candidate["quantity"],
            float(candidate["limit_price"]),
            account=package.account,
            orderRef=ref,
            tif="DAY",
            outsideRth=False,
            transmit=True,
        )
        validate_quantity(
            candidate["signed"], action=order.action, quantity=order.totalQuantity
        )
        (display or LiveDisplay()).sending(ref, order, symbol)
        try:
            trade = ib.placeOrder(contract, order)
            for _ in range(40):
                if (
                    trade.orderStatus.status in {"PreSubmitted", "Submitted", "Filled"}
                    and trade.orderStatus.permId
                ):
                    return dict(
                        order_ref=ref,
                        status=trade.orderStatus.status,
                        perm_id=trade.orderStatus.permId,
                        filled=str(trade.orderStatus.filled),
                        quantity=candidate["quantity"],
                        action=candidate["action"],
                    )
                if (
                    trade.orderStatus.status
                    in {"Inactive", "Cancelled", "ApiCancelled"}
                    or not ib.isConnected()
                ):
                    break
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            journal.set_paused(package.book, True)
            print(
                f"{ref}: interrupted after send attempt; inspect TWS, book paused.",
                flush=True,
            )
            raise
        except Exception as exc:
            raise UncertainSubmission(
                f"{ref}: send outcome unknown; check TWS, do not resend"
            ) from exc
        raise UncertainSubmission(
            f"{ref}: no verified acceptance; check TWS, do not resend"
        )
    finally:
        ib.disconnect()


async def run_daily_stocks(journal, package, directory, *, port, confirm, color=False):
    """One account, automatic stock queue; no hedge or cancel/replace writes."""
    if confirm != f"LIVE {package.account} {package.day} ALL STOCKS":
        raise ValueError(
            "Confirmation must exactly match live account, date and ALL STOCKS"
        )
    if journal.paused(package.book):
        raise ValueError("Book is paused")
    opening, cutoff = REGULAR_OPEN_ET, REGULAR_CLOSE_ET
    et = ZoneInfo("America/New_York")
    symbols = tuple(
        i.symbol
        for i in package.intents
        if i.kind == "stock" and i.child and i.symbol not in MANUAL_ONLY_INSTRUMENTS
    )
    watched = tuple(
        dict.fromkeys(
            (*symbols, *(i.symbol for i in package.intents if i.opening or i.desired))
        )
    )[:50]
    if not watched:
        print("No holdings or daily children to monitor.", flush=True)
        return

    def clock():
        now = datetime.now(timezone.utc)
        local = now.astimezone(et)
        if local.date().isoformat() != package.day or local.weekday() >= 5:
            raise ValueError("Target date is not today's New York weekday")
        return now, local

    if clock()[1].time() >= cutoff:
        print("Regular session ended; no orders sent.", flush=True)
        return
    print(
        f"{package.book} LIVE {package.day} | {len(symbols)} stock children | "
        "new sends during IB regular trading hours; hedges are not submitted",
        flush=True,
    )
    attempted = {}
    denied = set()
    xme_legs = None
    xme_input_error = None
    if package.book == "main":
        try:
            xme_legs = load_xme_legs(directory, package)
        except (OSError, KeyError, ValueError) as exc:
            xme_input_error = str(exc)
    display = LiveDisplay(
        color=color,
        intents=package.intents,
        strategy_fallback=inventory_strategy_fallback(xme_legs or {}),
    )
    client_id = 85 if package.book == "main" else 86
    async with aclosing(
        observe_readonly(
            port=port,
            client_id=client_id,
            books=(package.book,),
            symbols=watched,
            seconds=0,
            interval=3,
            progress=lambda m: print(m, flush=True),
        )
    ) as snapshots:
        async for data in snapshots:
            now, local = clock()
            if local.time() >= cutoff or journal.paused(package.book):
                break
            if not data["connected"]:
                raise ValueError(
                    "Observer disconnected; check any working orders in TWS"
                )
            # A bad contract subscription blocks its own leg; an incomplete
            # account-wide snapshot blocks every leg this round.
            data = dict(
                data,
                request_failures=[
                    f
                    for f in data["request_failures"]
                    if not f["request"].startswith("qualify:")
                ],
            )
            account = data["accounts"][package.book]

            def owns_execution(fill):
                symbol = fill["symbol"]
                if fill.get("account") != package.account or symbol not in symbols:
                    return False
                previous = attempted.get(symbol)
                if (
                    previous
                    and previous.get("perm_id")
                    and previous["perm_id"] == fill.get("perm_id")
                ):
                    return True
                return fill.get("order_ref") == order_reference(
                    package, symbol
                ) and attempt_exists(journal, package, symbol)

            display.fills(account["executions"], owns=owns_execution)
            for order in account["open_orders"]:
                previous = attempted.get(order["symbol"])
                if (
                    previous
                    and order["order_ref"] == previous["order_ref"]
                    and (
                        number(order["total_quantity"]) != previous["quantity"]
                        or order["action"] != previous["action"]
                    )
                ):
                    journal.set_paused(package.book, True)
                    raise ValueError(
                        "TWS order quantity/direction changed; book paused; check TWS"
                    )
            candidates, states = [], []
            quote_by_symbol = {q["symbol"]: q for q in data.get("quotes", ())}
            for symbol in symbols:
                if attempt_exists(journal, package, symbol):
                    states.append((symbol, "ATTEMPTED", ""))
                elif symbol in denied:
                    states.append((symbol, "APPROVAL_NOT_USED", ""))
                else:
                    try:
                        candidate, _ = live_candidate(
                            package, data, symbol, now=now, paused=False
                        )
                    except ValueError as exc:
                        detail = str(exc)
                        if detail.startswith(f"{symbol}: "):
                            status = detail.split(": ", 1)[1]
                            reason = ""
                            if status == "BLOCKED_QUOTE":
                                reasons = quote_by_symbol.get(symbol, {}).get(
                                    "quote_reasons", ()
                                )
                                reason = ", ".join(reasons)
                            states.append((symbol, status, reason))
                        elif detail.startswith("Passive limit is outside"):
                            states.append(
                                (
                                    symbol,
                                    "PRICE_COLLAR",
                                    "adverse >25 bps vs prior close",
                                )
                            )
                        else:
                            states.append((symbol, "BLOCKED", detail))
                    else:
                        candidates.append(candidate)
                        states.append(
                            (
                                symbol,
                                "READY" if local.time() >= opening else "WAIT_OPEN",
                                f"reduction at collar ${candidate['limit_price']}"
                                if candidate.get("limit_at_collar")
                                else "",
                            )
                        )
            try:
                bridge = inventory_rows(
                    package, account, states, complete=not data["request_failures"]
                )
            except (KeyError, TypeError, ValueError):
                bridge = None
            hedge_preview = xme_input_error
            if xme_legs is not None:
                try:
                    hedge_preview = xme_scenarios(package, bridge, xme_legs)
                except (ValueError, TypeError, KeyError) as exc:
                    hedge_preview = str(exc)
            display.snapshot(
                local,
                package.book,
                account,
                bridge,
                hedge_preview=hedge_preview,
                quotes=quote_by_symbol,
            )
            if local.time() < opening:
                continue
            for candidate in sorted(
                candidates, key=lambda c: (-number(c["notional_usd"]), c["symbol"])
            ):
                symbol = candidate["symbol"]
                if clock()[1].time() >= cutoff or journal.paused(package.book):
                    break
                try:
                    result = await submit_daily_stock(
                        journal,
                        package,
                        directory,
                        symbol=symbol,
                        port=port,
                        confirm=f"LIVE {package.account} {package.day} {symbol}",
                        display=display,
                    )
                except UncertainSubmission:
                    journal.set_paused(package.book, True)
                    raise
                except ValueError as exc:
                    display.event("NOT SENT", f"{symbol}: {exc}", "33")
                    if str(exc).startswith(
                        ("Large order not approved", "Order changed after approval")
                    ):
                        denied.add(symbol)
                else:
                    attempted[symbol] = result
                    display.accepted(symbol, result)
    print(
        f"{package.book}: queue stopped; submitted DAY orders may still be open in TWS.",
        flush=True,
    )
