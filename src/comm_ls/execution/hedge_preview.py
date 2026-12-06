"""Read-only XME scenario around the published integer hedge target."""

import csv
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .planner import number, shares


def load_xme_legs(directory, package):
    with (directory / "strategy_legs.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        rows = list(csv.DictReader(file))
    if not rows or any(row.get("target_date") != package.day for row in rows):
        raise ValueError("missing or mismatched dated strategy legs")
    result = {}
    for row in rows:
        if row["instrument_type"] == "stock":
            result.setdefault(row["instrument"], []).append(row)
    missing = [
        r
        for legs in result.values()
        for r in legs
        if (
            r.get("strategy") == "metals"
            and r.get("sector_hedge") == "XME"
            and r.get("market_hedge") == "SPY"
            and not r.get("sector_beta", "").strip()
            and r.get("post_child_shares")
            and shares(r["post_child_shares"]) == 0
            and shares(r["current_shares"]) != 0
        )
    ]
    if missing:
        try:
            _restore_exit_betas(directory, package, missing)
        except (ImportError, OSError, KeyError, TypeError, ValueError) as exc:
            for row in missing:
                if not row.get("sector_beta"):
                    row["_beta_unavailable"] = str(exc)
    return result


def _restore_exit_betas(directory, package, exits):
    """Read-only fallback for already published legacy packages."""
    from scripts.generate_cl_v32_daily_targets import (
        load_equity_panel,
        load_price_returns_and_raw_closes,
        two_factor_beta,
    )

    meta = json.loads((directory / "beta_publication.json").read_text())
    as_of = meta["as_of"]
    if (
        meta["beta_mode"] != "legacy_daily_beta"
        or meta["target_date"] != package.day
        or date.fromisoformat(as_of) >= date.fromisoformat(package.day)
    ):
        raise ValueError("unverified legacy beta cutoff")
    if any(
        r["as_of_date"] != as_of or r["previous_close_date"] != as_of for r in exits
    ):
        raise ValueError("exit prices do not match the package cutoff")
    root = directory.resolve().parents[1]
    names = sorted({r["instrument"] for r in exits})
    panel = load_equity_panel(root / "data/processed/equity_processed.parquet", names)
    returns = (
        panel.pivot(index="date", columns="ticker", values="raw_return")
        .sort_index()
        .loc[:as_of]
    )
    bench, _ = load_price_returns_and_raw_closes(
        root / "data/equity/yfinance", ["SPY", "XME"]
    )
    bench = bench.loc[:as_of]
    for row in exits:
        symbol = row["instrument"]
        stock = returns[symbol].dropna()
        if any(
            series.empty or series.index[-1].date().isoformat() != as_of
            for series in (stock, bench["SPY"].dropna(), bench["XME"].dropna())
        ):
            raise ValueError(f"{symbol}: missing returns at the package cutoff")
        _, sector_beta, _ = two_factor_beta(stock, bench["SPY"], bench["XME"], 252, 126)
        row["sector_beta"] = str(number(sector_beta))


def inventory_strategy_fallback(legs):
    """Display ownership for names with no active component in combined targets."""
    result = {}
    for symbol, parts in legs.items():
        try:
            owners = {r["strategy"] for r in parts if any(_leg_shares(r))}
        except (KeyError, ValueError):
            continue
        if len(owners) == 1:
            result[symbol] = owners.pop()
    return result


def _leg_shares(row):
    opening = shares(row["current_shares"])
    post_child = row.get("post_child_shares")
    if row.get("strategy") == "agri_v43" and (
        post_child is None or not str(post_child).strip()
    ):
        # Agri can omit this derived field. Use the published integer child,
        # not its unconstrained target; the caller reconciles the combined sum.
        return opening, opening + shares(row["rounded_trade_shares"])
    return opening, shares(post_child)


def xme_scenarios(package, bridge, legs):
    """Hold fixed other package assumptions, and delta-hedge actual share deviations."""
    if bridge is None:
        raise ValueError("incomplete holdings bridge")
    intents = {i.symbol: i for i in package.intents}
    hedge = intents.get("XME")
    if not hedge or hedge.kind != "hedge":
        raise ValueError("XME missing from package")
    rows = {row[0]: row for row in bridge}
    hedge_row = rows.get("XME")
    current, working = (hedge_row[1], hedge_row[2]) if hedge_row else (0, 0)
    if (
        current is None
        or working is None
        or (hedge_row and hedge_row[5] == "RECONCILE")
    ):
        raise ValueError("XME inventory or working orders need reconciliation")
    current, working = shares(current), shares(working)

    held_exposure = projected_exposure = Decimal(0)
    pending_names = []
    for symbol, held, pending, _, target, state, _ in bridge:
        intent = intents.get(symbol)
        if intent is None:
            raise ValueError(f"{symbol} not attributable to this package")
        if intent.kind != "stock":
            continue
        if held is None or pending is None:
            raise ValueError(f"{symbol} inventory ambiguous")
        if held == target and not pending:
            continue
        parts = legs.get(symbol, ())
        try:
            relevant = [
                (row, opening, close)
                for row in parts
                for opening, close in [_leg_shares(row)]
                if opening or close
            ]
        except (KeyError, ValueError) as exc:
            raise ValueError(
                f"{symbol}: invalid package strategy-leg shares: {exc}"
            ) from exc
        if (
            not relevant
            or sum(opening for _, opening, _ in relevant) != intent.opening
            or sum(close for _, _, close in relevant) != target
        ):
            raise ValueError(f"{symbol} cannot be attributed to package strategy legs")
        relevant = [r for r, _, _ in relevant]
        mapping = {r["sector_hedge"] for r in relevant}
        if "XME" not in mapping:
            continue
        if mapping != {"XME"} or state == "RECONCILE":
            raise ValueError(f"{symbol} XME exposure or pending orders ambiguous")
        if any(not str(r.get("sector_beta") or "").strip() for r in relevant):
            reason = next(
                (r["_beta_unavailable"] for r in relevant if "_beta_unavailable" in r),
                "",
            )
            raise ValueError(
                f"{symbol}: XME beta unavailable" + (f" ({reason})" if reason else "")
            )
        beta = {number(r["sector_beta"]) for r in relevant}
        if len(beta) != 1 or any(
            number(r["previous_close"]) != intent.previous_close for r in relevant
        ):
            raise ValueError(f"{symbol} XME beta or price ambiguous")
        exposure_per_share = beta.pop() * intent.previous_close
        held_exposure += (held - target) * exposure_per_share
        projected_exposure += (held + pending - target) * exposure_per_share
        if pending:
            pending_names.append(symbol)

    def scenario(exposure):
        correction = int(
            (-exposure / hedge.previous_close).to_integral_value(rounding=ROUND_HALF_UP)
        )
        target = hedge.desired + correction
        return target, target - current - working

    return scenario(held_exposure), scenario(projected_exposure), tuple(pending_names)
