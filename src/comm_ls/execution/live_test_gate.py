"""Read-only preparation/validation for a future one-share Crypto live test.

There is NO submit, modify or cancel interface here. A draft is NOT an approval.
The eventual write adapter must be separately reviewed and use a fresh snapshot.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .ib_readonly import collect_readonly
from .planner import BOOKS, number, shares, utc


ACCOUNT = BOOKS["crypto"][1]
PILOT_SYMBOLS = frozenset({"COIN", "MSTR"})


def validate_probe_port(port):
    # Port is routing, not evidence of account identity; account gates still apply.
    if type(port) is not int or port not in {4001, 7496}:
        raise ValueError("Crypto probe supports localhost Gateway4001 or TWS7496 only")
    return port


def digest(payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def build_draft(observation: dict, *, symbol: str, now: datetime, port=4001) -> dict:
    validate_probe_port(port)
    if symbol not in PILOT_SYMBOLS:
        raise ValueError("Initial Crypto test scope is COIN/MSTR only")
    if now.tzinfo is None:
        raise ValueError("Timezone-aware clock required")
    now = now.astimezone(timezone.utc)
    if observation.get("mode") != "IB_READ_ONLY_OBSERVATION" or not observation.get(
        "connected"
    ):
        raise ValueError("Requires a successful read-only IB observation")
    if observation.get("request_failures"):
        raise ValueError("Incomplete IB observation")
    age = (now - utc(observation["observed_at"])).total_seconds()
    if not 0 <= age <= 10:
        raise ValueError("Observation too old or clock skew")
    account = observation["accounts"]["crypto"]
    if account["account"] != ACCOUNT or ACCOUNT not in observation["managed_accounts"]:
        raise ValueError("Wrong Crypto account")
    if account["open_orders"]:
        raise ValueError(
            "API-visible working Crypto orders exist; reconcile before test"
        )
    quotes = [q for q in observation["quotes"] if q["symbol"] == symbol]
    if len(quotes) != 1:
        raise ValueError("Missing/duplicate qualified quote")
    q = quotes[0]
    if (
        not q.get("quote_checks_pass")
        or q["market_data_type"] != 1
        or q["currency"] != "USD"
    ):
        diagnostic = {
            k: q.get(k)
            for k in (
                "symbol",
                "market_data_type",
                "bid",
                "ask",
                "bid_size",
                "ask_size",
                "bid_received_at",
                "ask_received_at",
                "spread_bps",
                "min_tick",
                "quote_reasons",
            )
        }
        diagnostic["api_messages"] = observation.get("api_messages", [])
        raise ValueError(
            "Live quote checks failed: " + json.dumps(diagnostic, allow_nan=False)
        )
    for side in ("bid", "ask"):
        if not 0 <= (now - utc(q[f"{side}_received_at"])).total_seconds() <= 10:
            raise ValueError("Stale quote side")
    bid, ask, tick = number(q["bid"]), number(q["ask"]), number(q["min_tick"])
    if (
        not 0 < bid <= ask
        or tick <= 0
        or (ask - bid) / ((ask + bid) / 2) > number(".0075")
    ):
        raise ValueError("Invalid/wide quote or tick")
    positions = [p for p in account["positions"] if p["symbol"] == symbol]
    if len(positions) != 1:
        raise ValueError("Missing/ambiguous position")
    p = positions[0]
    if (
        p["security_type"] != "STK"
        or p["currency"] != "USD"
        or p["con_id"] != q["con_id"]
        or p["con_id"] <= 0
    ):
        raise ValueError("Position/qualified contract mismatch")
    current = shares(p["quantity"])
    if current > -1:
        raise ValueError(
            "Pilot only buys back one existing short share; no new long/short"
        )
    # Passive candidate only. Receiving this draft NEVER authorizes transmission.
    price = (bid // tick) * tick
    if not 0 < price <= 1000:
        raise ValueError("Pilot notional must be positive and at most USD1000")
    payload = dict(
        intent_id=uuid4().hex,
        book="crypto",
        broker_port=port,
        account=ACCOUNT,
        symbol=symbol,
        con_id=p["con_id"],
        currency="USD",
        action="BUY",
        quantity=1,
        order_type="LMT",
        limit_price=str(price),
        tif="DAY",
        outside_rth=False,
        expected_position=current,
        expected_position_if_filled=current + 1,
        created_at=now.isoformat(),
        expires_at=(now + timedelta(seconds=120)).isoformat(),
        source_observed_at=observation["observed_at"],
        bid=str(bid),
        ask=str(ask),
        min_tick=str(tick),
        notional_usd=str(price),
        warning_over_500=price > 500,
        purpose="one_share_buy_to_cover_order_lifecycle_test",
    )
    return dict(
        state="DRAFT_NOT_APPROVED",
        can_submit_to_ib=False,
        payload=payload,
        digest=digest(payload),
        requires_operator_fill_risk_ack=True,
        requires_no_concurrent_manual_trading_ack=True,
        visibility_warning=observation.get("visibility_warning"),
        warning="RTH-only DAY limit can remain until the open if cancellation fails. "
        "A cancel request is not a confirmed cancellation. Preparation never submits; "
        "the separate live probe requires exact explicit approval.",
    )


def validate_draft(draft: dict, *, now: datetime) -> dict:
    """Reject tampering/expiry; validation is not permission to submit."""
    p = draft["payload"]
    validate_probe_port(p.get("broker_port", 4001))
    if (
        draft.get("state") != "DRAFT_NOT_APPROVED"
        or draft.get("can_submit_to_ib") is not False
    ):
        raise ValueError("Draft is not a submission authorization")
    if draft["digest"] != digest(p):
        raise ValueError("Draft contents changed")
    if (
        p["book"] != "crypto"
        or p["account"] != ACCOUNT
        or p["symbol"] not in PILOT_SYMBOLS
        or p["quantity"] != 1
        or type(p["quantity"]) is not int
        or p["action"] != "BUY"
        or p["order_type"] != "LMT"
        or p["tif"] != "DAY"
        or p["outside_rth"] is not False
    ):
        raise ValueError("Draft outside restricted pilot scope")
    if now.tzinfo is None or not utc(p["created_at"]) <= now < utc(p["expires_at"]):
        raise ValueError("Draft expired/clock invalid")
    if utc(p["expires_at"]) - utc(p["created_at"]) > timedelta(seconds=120):
        raise ValueError("Draft validity too long")
    price, bid, ask, tick = (
        number(p[k]) for k in ("limit_price", "bid", "ask", "min_tick")
    )
    if (
        not 0 < price <= 1000
        or shares(p["expected_position"]) > -1
        or p["expected_position_if_filled"] != shares(p["expected_position"]) + 1
        or type(p["con_id"]) is not int
        or p["con_id"] <= 0
        or p["currency"] != "USD"
        or number(p["notional_usd"]) != price
    ):
        raise ValueError("Invalid pilot price/inventory")
    if not 0 < bid <= ask or tick <= 0 or price > bid or price % tick != 0:
        raise ValueError("Invalid passive limit/tick")
    return p


async def prepare_readonly(*, symbol: str, port=4001, client_id=74) -> dict:
    validate_probe_port(port)
    if symbol not in PILOT_SYMBOLS:
        raise ValueError("Initial Crypto test scope is COIN/MSTR only")
    observation = await collect_readonly(
        port=port,
        client_id=client_id,
        seconds=0,
        quote_wait_seconds=8,
        symbols=(symbol,),
        books=("crypto",),
    )
    return build_draft(
        observation, symbol=symbol, now=datetime.now(timezone.utc), port=port
    )
