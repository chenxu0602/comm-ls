"""Deterministic, fail-closed preview of one account's approved daily children.

This module deliberately cannot submit orders. Snapshots are offline inputs,
not authenticated IB evidence. Hedge rows are ALWAYS deferred until a later
actual-inventory hedge implementation is reviewed.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


BOOKS = {"main": ("targets", "U20528890"), "crypto": ("targets-crypto", "U21101183")}
MANUAL_ONLY_INSTRUMENTS = frozenset({"FSUGY"})
EXEMPTIONS = {
    "liquidation",
    "risk_reduction",
    "corporate_event_exit",
    "error_correction",
}


def number(value) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid number: {value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"Nonfinite number: {value!r}")
    return result


def shares(value) -> int:
    value = number(value)
    if value != value.to_integral_value():
        raise ValueError("Fractional shares are not supported in phase 1")
    return int(value)


def utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamps must include timezone")
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class Intent:
    symbol: str
    kind: str
    opening: int
    desired: int
    child: int
    previous_close: Decimal
    component: str = ""


@dataclass(frozen=True)
class Package:
    book: str
    account: str
    day: str
    digest: str
    intents: tuple[Intent, ...]


def load_package(directory: Path, *, book: str, day: str) -> Package:
    """Read an exact-date formal package; never scan 'latest' or cached stages."""
    directory = Path(directory).resolve()
    date.fromisoformat(day)
    root, account = BOOKS[book]
    if directory.name != day or directory.parent.name != root:
        raise ValueError(f"Expected {root}/{day}, not {directory}")
    if any(
        part in {"cached", "legacy", "production_before"} for part in directory.parts
    ):
        raise ValueError(
            "Staging/backup packages cannot be previewed as formal production"
        )
    names = ["targets.csv", "orders.csv", "beta_publication.json"]
    names += [
        n
        for n in ("component_legs.csv", "betas.csv", "summary.csv")
        if (directory / n).exists()
    ]
    payloads = {n: (directory / n).read_bytes() for n in names}
    manifest = json.loads(payloads["beta_publication.json"])
    if (
        manifest.get("beta_mode") != "legacy_daily_beta"
        or manifest.get("target_date") != day
    ):
        raise ValueError("Wrong beta mode or publication date")
    asof = date.fromisoformat(manifest["as_of"])
    if asof >= date.fromisoformat(day):
        raise ValueError("Signal date must precede target date")
    digest = hashlib.sha256()
    for name in sorted(payloads):
        digest.update(name.encode() + b"\0" + payloads[name] + b"\0")

    def rows(name):
        return list(csv.DictReader(io.StringIO(payloads[name].decode("utf-8-sig"))))

    intents = {}
    for row in rows("targets.csv"):
        symbol = row["instrument"].strip()
        if not symbol or symbol != symbol.upper() or symbol in intents:
            raise ValueError(f"Invalid or duplicate symbol: {symbol}")
        if row["target_date"] != day or row["as_of_date"] != asof.isoformat():
            raise ValueError(f"Wrong row dates: {symbol}")
        if row.get("currency", "USD") != "USD":
            raise ValueError("Only explicit USD instruments supported")
        kind = row["instrument_type"]
        if kind not in {"stock", "hedge"}:
            raise ValueError(f"Unsupported instrument type: {kind}")
        opening, child = (
            shares(row["current_shares"]),
            shares(row["rounded_trade_shares"]),
        )
        desired = shares(row["post_child_shares"])
        if opening + child != desired or opening * desired < 0:
            raise ValueError(f"Invalid child inventory identity/reversal: {symbol}")
        close = number(row["previous_close"])
        if close <= 0:
            raise ValueError(f"Invalid reference close: {symbol}")
        intents[symbol] = Intent(
            symbol, kind, opening, desired, child, close, row.get("component") or ""
        )
    if not intents:
        raise ValueError("Empty target package")
    observed = {}
    for row in rows("orders.csv"):
        symbol = row["instrument"]
        if symbol in observed or symbol not in intents:
            raise ValueError(f"Duplicate/foreign order: {symbol}")
        qty = shares(row["rounded_trade_shares"])
        if qty == 0 or qty != intents[symbol].child or row["target_date"] != day:
            raise ValueError(f"Order/target mismatch: {symbol}")
        action = row.get("execution_action", "BUY" if qty > 0 else "SELL")
        if action != ("BUY" if qty > 0 else "SELL"):
            raise ValueError(f"Order action mismatch: {symbol}")
        observed[symbol] = qty
    if observed != {s: i.child for s, i in intents.items() if i.child}:
        raise ValueError("Orders do not equal nonzero daily children")
    # Detect concurrent Git/file updates while reading, rather than accepting a
    # transient mix. A later publisher must additionally supply a ready manifest.
    if any((directory / n).read_bytes() != content for n, content in payloads.items()):
        raise ValueError("Package changed during read")
    return Package(book, account, day, digest.hexdigest(), tuple(intents.values()))


def validate_quantity(approved_signed: int, *, action: str, quantity) -> None:
    """Independent quantity boundary; reusable by a future broker adapter."""
    q = shares(quantity)
    if q <= 0 or action not in {"BUY", "SELL"}:
        raise ValueError("Invalid submitted action/quantity")
    actual = q if action == "BUY" else -q
    if actual != approved_signed:
        raise ValueError(f"Submitted {actual} != approved {approved_signed}")


def plan(
    package: Package,
    snapshot: dict,
    *,
    now: datetime,
    paused: bool = False,
    exceptions: dict | None = None,
) -> list[dict]:
    """Offline report only. No status in this report authorizes transmission.

    Manual positions outside the approved opening-to-child interval fail closed.
    Existing working orders are preserved, never repriced or replaced. Their
    reported remaining quantity is reserved; ambiguous/opposite orders block.
    Exceptions are explicit reviewed intent tags, not guessed from SELL action.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    if (
        snapshot.get("account") != package.account
        or snapshot.get("session_date") != package.day
    ):
        raise ValueError("Snapshot account/session mismatch")
    if now.date().isoformat() != package.day:
        # UTC date is adequate for this RTH-only offline preview, not an exchange calendar.
        raise ValueError("Only same-UTC-date offline previews supported")
    age = (now - utc(snapshot["as_of"])).total_seconds()
    if not 0 <= age <= 30 or not snapshot.get("complete", False):
        raise ValueError("Incomplete, future or stale broker snapshot")
    if not isinstance(snapshot.get("session_open"), bool):
        raise ValueError("Missing session state")
    positions = {s: shares(v) for s, v in snapshot["positions"].items()}
    symbols = {i.symbol for i in package.intents}
    if any(q != 0 and s not in symbols for s, q in positions.items()):
        raise ValueError("Unknown nonzero inventory; manual reconciliation required")
    exceptions = exceptions or {}
    if set(exceptions) - symbols or any(
        v not in EXEMPTIONS for v in exceptions.values()
    ):
        raise ValueError("Unknown exemption tag/instrument")
    working = {}
    seen_ids = set()
    for order in snapshot["open_orders"]:
        oid = str(order["id"])
        if (
            oid in seen_ids
            or order["account"] != package.account
            or order["symbol"] not in symbols
        ):
            raise ValueError("Duplicate/foreign working order")
        seen_ids.add(oid)
        q = shares(order["remaining_signed"])
        if not q:
            raise ValueError("Working order must have nonzero remainder")
        working.setdefault(order["symbol"], []).append(order)
    report = []
    for intent in package.intents:
        current = positions.get(intent.symbol, 0)
        orders = working.get(intent.symbol, [])
        pending = sum(shares(o["remaining_signed"]) for o in orders)
        remaining = intent.desired - current - pending
        exemption = exceptions.get(intent.symbol)
        if exemption is None and intent.opening != 0 and intent.desired == 0:
            exemption = "liquidation"
        row = dict(
            symbol=intent.symbol,
            kind=intent.kind,
            opening=intent.opening,
            current=current,
            desired=intent.desired,
            working=pending,
            remaining=remaining,
            notional_usd=None,
            warning=False,
            requires_confirmation=False,
            exemption=exemption,
            working_orders=orders,
            manual_only=intent.symbol in MANUAL_ONLY_INSTRUMENTS,
        )
        report.append(row)
        row["status"] = "NO_TRADE"
        if paused:
            row["status"] = "PAUSED"
            continue
        if row["manual_only"]:
            # Observe inventory/working orders, but do not reprice, replace,
            # liquidate or create an automatic child, even with an exit tag.
            row["status"] = "MANUAL_ONLY"
            continue
        lo, hi = sorted((intent.opening, intent.desired))
        if not lo <= current <= hi:
            row["status"] = "MANUAL_RECONCILIATION"
            continue
        if orders:
            # Opposite or oversize orders must never be treated as safe netting.
            delta = intent.desired - current
            bad = any(shares(o["remaining_signed"]) * delta <= 0 for o in orders)
            bad |= abs(pending) > abs(delta)
            row["status"] = "MANUAL_RECONCILIATION" if bad else "WAIT_WORKING_ORDER"
            continue
        if remaining == 0:
            continue
        quote = snapshot["quotes"].get(intent.symbol)
        if not quote:
            row["status"] = "BLOCKED_QUOTE"
            continue
        try:
            bid, ask = number(quote["bid"]), number(quote["ask"])
            quote_age = (now - utc(quote["as_of"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            row["status"] = "BLOCKED_QUOTE"
            continue
        if (
            not (0 < bid <= ask)
            or not 0 <= quote_age <= 10
            or quote.get("data_type") != "live"
        ):
            row["status"] = "BLOCKED_QUOTE"
            continue
        price = ask if remaining > 0 else bid
        notional = abs(remaining) * price
        # The percentage exception relaxes only the dollar floor. Use the
        # remaining trade and actual nonzero inventory, not package opening.
        if (
            notional < 100
            and exemption is None
            and current != 0
            and 100 * abs(remaining) >= 15 * abs(current)
        ):
            exemption = "rebalance_ge_15pct"
            row["exemption"] = exemption
        # Parent child size prevents splitting/buffered partials evading review.
        approval_notional = max(abs(intent.child), abs(remaining)) * price
        row.update(
            notional_usd=str(notional),
            warning=approval_notional > 500,
            requires_confirmation=approval_notional > 1000,
        )
        if intent.kind == "hedge":
            row["status"] = "DEFER_ACTUAL_INVENTORY_HEDGE"
        elif (ask - bid) / ((ask + bid) / 2) > Decimal("0.0075"):
            row["status"] = "BLOCKED_SPREAD"
        elif not snapshot["session_open"]:
            row["status"] = "WAIT_OPEN"
        elif abs(remaining) < 1 or (notional < 100 and exemption is None):
            row["status"] = "SKIP_SMALL_REBALANCE"
        elif row["requires_confirmation"]:
            row["status"] = "REQUIRES_HUMAN_CONFIRMATION"
        else:
            row["status"] = "PREVIEW_ONLY"
    if any(r["status"] == "MANUAL_RECONCILIATION" for r in report):
        for row in report:
            if row["status"] == "PREVIEW_ONLY":
                row["status"] = "BLOCKED_ACCOUNT_RECONCILIATION"
    phases = {"stock": 0, "hedge": 1}
    return sorted(
        report,
        key=lambda x: (phases[x["kind"]], -number(x["notional_usd"] or 0), x["symbol"]),
    )
