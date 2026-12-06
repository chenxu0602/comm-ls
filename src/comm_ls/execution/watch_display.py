"""Terminal presentation for the read-only watcher; no planning logic."""

import os
from decimal import Decimal


STATUS_STYLES = {
    "PREVIEW_ONLY": "32",
    "REQUIRES_HUMAN_CONFIRMATION": "1;35",
    "BLOCKED_QUOTE": "33",
    "BLOCKED_SPREAD": "33",
    "MANUAL_ONLY": "35",
    "MANUAL_RECONCILIATION": "1;31",
    "BLOCKED_ACCOUNT_RECONCILIATION": "1;31",
    "DEFER_ACTUAL_INVENTORY_HEDGE": "36",
    "WAIT_WORKING_ORDER": "36",
    "SKIP_SMALL_REBALANCE": "2",
    "PAUSED": "1;33",
}

NOTE_LABELS = {
    "MISSING_VALID_BID_ASK_OR_SIZE": "missing bid/ask or size",
    "MISSING_OR_STALE_SIDE_TIMESTAMP": "stale/missing side time",
    "WIDE_SPREAD": "wide",
    "NO_SUBSCRIBED_QUOTE": "no subscribed quote",
}


def color_enabled(mode, stream):
    return mode == "always" or (
        mode == "auto"
        and stream.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )


def watch_table(rows, *, color=False):
    def paint(value, style):
        return f"\x1b[{style}m{value}\x1b[0m" if color and style else value

    def price(value):
        if value is None:
            return "-"
        whole, _, fraction = format(Decimal(str(value)), "f").partition(".")
        return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"

    header = (
        f"{'SYMBOL':<7} {'POS':>5} {'TGT':>5} {'WORK':>5} {'DELTA':>6} "
        f"{'BID':>8} {'ASK':>8} {'PASSIVE':>8} {'REF USD':>8}  STATUS / REASON"
    )
    lines = [paint(header, "1")]
    for row, quote, passive, notes in rows:
        status = row["status"]
        if passive is None and status == "PREVIEW_ONLY":
            style = "33"
        else:
            style = STATUS_STYLES.get(status)
        limit = paint(f"{price(passive):>8}", style if passive is not None else None)
        notional = row["notional_usd"]
        usd = "-" if notional is None else f"{Decimal(notional):,.2f}"
        why = [NOTE_LABELS.get(note, note) for note in notes]
        if "WIDE_SPREAD" in notes and quote.get("spread_bps") is not None:
            why[why.index("wide")] = f"wide {quote['spread_bps']:.1f} bps"
        if row.get("exemption") == "rebalance_ge_15pct" and status in {
            "PREVIEW_ONLY",
            "REQUIRES_HUMAN_CONFIRMATION",
        }:
            why.append("≥15% of position; $100 floor waived")
        if row["warning"]:
            why.append(">$500")
        if row["requires_confirmation"]:
            why.append(">$1k approval")
        detail = paint(" / ".join(why), "2")
        lines.append(
            f"{row['symbol']:<7} {row['current']:>5} {row['desired']:>5} "
            f"{row['working']:>5} {int(row['remaining']):>+6} "
            f"{price(quote.get('bid')):>8} {price(quote.get('ask')):>8} "
            f"{limit} {usd:>8}  {paint(status, style)}" + (f"  {detail}" if why else "")
        )
    if not rows:
        lines.append("No target differences or working orders to display.")
    return "\n".join(lines)
