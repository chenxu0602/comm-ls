"""Pure monitoring primitives for live orders and book-level intraday PnL.

No IB connection or order mutation lives here. These functions are shared by
the future event-driven runtime and can be exhaustively tested offline.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from .planner import number, shares


@dataclass(frozen=True)
class OrderIdentity:
    account: str
    symbol: str
    con_id: int
    order_id: int
    perm_id: int
    order_ref: str
    action: str
    total_quantity: int


def inspect_order_update(expected: OrderIdentity, observed: dict) -> dict:
    """Classify an IB order update without changing or cancelling the order.

    Manual price edits are observable and left alone. Identity or quantity
    changes require an account pause and operator review; the runtime must not
    quietly restore the strategy's original values or submit a replacement.
    """
    identity_fields = (
        "account",
        "symbol",
        "con_id",
        "order_id",
        "perm_id",
        "order_ref",
        "action",
    )
    mismatches = [
        field
        for field in identity_fields
        if observed.get(field) != getattr(expected, field)
    ]
    try:
        quantity = shares(observed.get("total_quantity"))
    except ValueError:
        quantity = None
    if mismatches or quantity is None:
        return dict(
            state="MANUAL_RECONCILIATION",
            pause_account=True,
            identity_mismatches=mismatches,
            observed_quantity=quantity,
            manual_price_change=False,
        )
    if quantity != expected.total_quantity:
        return dict(
            state="MANUAL_QUANTITY_CHANGE",
            pause_account=True,
            identity_mismatches=[],
            expected_quantity=expected.total_quantity,
            observed_quantity=quantity,
            manual_price_change=False,
        )
    try:
        manual_price_change = number(observed.get("limit_price")) != number(
            observed.get("submitted_limit_price")
        )
    except ValueError:
        manual_price_change = False
    return dict(
        state="WORKING_MANUAL_PRICE" if manual_price_change else "WORKING",
        pause_account=False,
        identity_mismatches=[],
        observed_quantity=quantity,
        manual_price_change=manual_price_change,
        current_limit_price=observed.get("limit_price"),
    )


def daily_mark_pnl(
    *,
    opening_shares,
    previous_close,
    fills: Iterable[dict],
    mark,
) -> dict:
    """Mark a book's positions from prior close through today's fills.

    Fill rows require signed `shares` (+buy/-sell) and `price`; `commission`
    defaults to zero only when explicitly known. Opening inventory is marked
    from previous close. Returns a null PnL if any essential mark/fill input is
    invalid, rather than using last price or a synthetic value.
    """
    opening = shares(opening_shares)
    position = opening
    basis = number(previous_close)
    mark = number(mark)
    if basis <= 0 or mark <= 0:
        raise ValueError("PnL marks must be positive")
    if position == 0:
        basis = Decimal(0)
    realized = Decimal(0)
    commissions = Decimal(0)
    commissions_complete = True
    fill_count = 0
    for fill in fills:
        signed = shares(fill["shares"])
        price = number(fill["price"])
        commission_value = fill.get("commission")
        if commission_value is None:
            commissions_complete = False
            commission = Decimal(0)
        else:
            commission = number(commission_value)
        if signed == 0 or price <= 0 or commission < 0:
            raise ValueError("Invalid fill or commission")
        fill_count += 1
        commissions += commission
        if position == 0 or position * signed > 0:
            old_abs, add_abs = abs(position), abs(signed)
            basis = (
                (basis * old_abs + price * add_abs) / (old_abs + add_abs)
                if old_abs + add_abs
                else Decimal(0)
            )
            position += signed
            continue
        closed = min(abs(position), abs(signed))
        if position > 0:
            realized += (price - basis) * closed
        else:
            realized += (basis - price) * closed
        old_position = position
        position += signed
        if position == 0:
            basis = Decimal(0)
        elif old_position * position < 0:
            # A fill crossed through flat; the residual starts at this fill.
            basis = price
    unrealized = (mark - basis) * position if position else Decimal(0)
    gross = realized + unrealized
    net = gross - commissions if commissions_complete else None
    return dict(
        opening_shares=opening,
        current_shares=position,
        previous_close=str(number(previous_close)),
        mark=str(mark),
        realized_gross=str(realized),
        unrealized_gross=str(unrealized),
        commissions=str(commissions),
        gross_pnl=str(gross),
        net_pnl=str(net) if net is not None else None,
        commissions_complete=commissions_complete,
        fill_count=fill_count,
        pnl_basis="prior_close_plus_intraday_fills",
    )
