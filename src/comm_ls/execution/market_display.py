"""Read-only quote and gross session P&L fields for the terminal."""

from datetime import time
from decimal import Decimal

from .planner import number, utc


def position_market(local, intent, held, quote, executions):
    values = dict(
        close=intent.previous_close if intent else None,
        open=None,
        last=None,
        bid=None,
        ask=None,
        pnl=None,
        last_fresh=False,
        quotes_fresh=False,
    )
    regular = local.weekday() < 5 and time(9, 30) <= local.time() < time(16)

    def session_tick(field):
        stamp = quote.get(f"{field}_received_at")
        if not stamp:
            return None
        received = utc(stamp).astimezone(local.tzinfo)
        return (
            received
            if received.date() == local.date()
            and time(9, 30) <= received.time() <= local.time()
            else None
        )

    try:
        for field in ("bid", "ask", "last"):
            raw = quote.get(field)
            if raw is not None and number(raw) > 0:
                values[field] = number(raw)
        realtime = quote.get("market_data_type") == 1
        if realtime and quote.get("quote_checks_pass"):
            values["quotes_fresh"] = True
        if (
            realtime
            and regular
            and session_tick("open")
            and quote.get("open") is not None
        ):
            opened = number(quote["open"])
            if opened > 0:
                values["open"] = opened
        last_tick = session_tick("last") if realtime and regular else None
        values["last_fresh"] = bool(
            last_tick and 0 <= (local - last_tick).total_seconds() <= 60
        )
        if (
            intent is None
            or held is None
            or not values["last_fresh"]
            or values["last"] is None
        ):
            return values
        signed_fills = {}
        for fill in executions:
            if fill["symbol"] != intent.symbol:
                continue
            if utc(fill["at"]).astimezone(local.tzinfo).date() != local.date():
                continue
            side = {"BOT": 1, "BUY": 1, "SLD": -1, "SELL": -1}.get(fill["side"])
            quantity, price = number(fill["shares"]), number(fill["price"])
            if not side or quantity <= 0 or price <= 0 or not fill.get("exec_id"):
                return values
            key = fill["exec_id"]
            pair = side * quantity, price
            if key in signed_fills and signed_fills[key] != pair:
                return values
            signed_fills[key] = pair
        if intent.opening + sum(qty for qty, _ in signed_fills.values()) != held:
            return values
        mark, close = values["last"], intent.previous_close
        pnl = Decimal(intent.opening) * (mark - close)
        pnl += sum(qty * (mark - price) for qty, price in signed_fills.values())
        values["pnl"] = pnl
    except (KeyError, TypeError, ValueError):
        pass  # A missing display input must not stop the stock queue.
    return values
