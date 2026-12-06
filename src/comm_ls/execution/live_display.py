"""Human-readable events for the account runner. No broker or journal writes."""

from decimal import Decimal
from shutil import get_terminal_size

from .market_display import position_market
from .planner import MANUAL_ONLY_INSTRUMENTS, number


STRATEGY_LABELS = {"cl_v43": "CL", "metals": "Metals", "agri_v43": "Agriculture"}
GROUP_ORDER = ("CL", "Metals", "Agriculture", "Crypto", "Unassigned", "Hedges")


def inventory_groups(rows, intents, *, book="main", strategy_fallback=None):
    """One row per account-netted ticker, grouped by strategy, not sleeve."""
    groups = {}
    for row in rows:
        symbol, held, pending, _, target, *_ = row
        intent = intents.get(symbol)
        components = (
            tuple(part.strip() for part in intent.component.split("|") if part.strip())
            if intent
            else ()
        )
        owners = tuple(
            dict.fromkeys(
                STRATEGY_LABELS[part.split(":", 1)[0]]
                for part in components
                if part.split(":", 1)[0] in STRATEGY_LABELS
            )
        )
        if intent and not owners and strategy_fallback:
            owner = STRATEGY_LABELS.get(strategy_fallback.get(symbol))
            if owner:
                owners = (owner,)
        group = (
            "Hedges"
            if intent and intent.kind == "hedge"
            else (
                owners[0]
                if owners
                else ("Crypto" if intent and book == "crypto" else "Unassigned")
            )
        )
        size = (held or target or pending or 0) if held is not None else 0
        side = "Long" if size > 0 else "Short" if size < 0 else "Flat / unknown"
        valued_shares = held if group == "CL" else size
        exposure = (
            abs(valued_shares) * intent.previous_close
            if intent and valued_shares is not None and held is not None
            else None
        )
        groups.setdefault(group, []).append(
            (side, exposure, row, owners if group == "Hedges" else owners[1:])
        )
    for group in GROUP_ORDER:
        members = groups.get(group)
        if not members:
            continue

        def sort_key(member):
            _, exposure, row, _ = member
            held = row[1]
            side_rank = 0
            if group == "CL":
                side_rank = (
                    0
                    if held is not None and held < 0
                    else (1 if held is not None and held > 0 else 2)
                )
            return side_rank, -(exposure or 0), row[0]

        yield (
            group,
            sorted(members, key=sort_key),
        )


def inventory_rows(package, account, states, *, complete):
    """Display-only bridge. Do not infer missing values on failed/ambiguous reads."""
    if not complete:
        return None
    positions, working, directions = {}, {}, {}
    unknown = set()
    for row in account["positions"]:
        symbol = row["symbol"]
        if symbol in positions:
            unknown.add(symbol)
        positions[symbol] = number(row["quantity"])
    for row in account["open_orders"]:
        symbol = row["symbol"]
        sign = {"BUY": 1, "SELL": -1}.get(row["action"])
        if sign is None or number(row["remaining"]) <= 0:
            unknown.add(symbol)
            continue
        directions.setdefault(symbol, set()).add(sign)
        working[symbol] = working.get(symbol, 0) + sign * number(row["remaining"])
    by_symbol = {symbol: (state, note) for symbol, state, note in states}
    targets = {intent.symbol: intent for intent in package.intents}
    result = []
    for symbol in sorted(set(targets) | set(positions) | set(working) | unknown):
        pos = positions.get(symbol, 0)
        pending = working.get(symbol, 0)
        intent = targets.get(symbol)
        target = intent.desired if intent is not None else None
        if symbol not in unknown and not any(
            (pos, pending, target, symbol in by_symbol)
        ):
            continue
        left = (
            target - pos - pending
            if target is not None and symbol not in unknown
            else None
        )
        state, note = by_symbol.get(symbol, ("", ""))
        if symbol in unknown or target is None:
            state, note = (
                "RECONCILE",
                "ambiguous snapshot" if symbol in unknown else "not in package",
            )
        elif len(directions.get(symbol, ())) > 1 or (
            pending
            and (pending * (target - pos) <= 0 or abs(pending) > abs(target - pos))
        ):
            state, note = "RECONCILE", "working orders conflict with target"
        elif left == 0:
            state, note = (
                ("WORKING", "target covered by pending orders")
                if pending
                else ("AT_TARGET", "")
            )
        elif state == "ATTEMPTED":
            note = "previous attempt; no auto-resend"
        elif not state:
            state = (
                "MANUAL_ONLY"
                if symbol in MANUAL_ONLY_INSTRUMENTS
                else ("HEDGE_DEFERRED" if intent.kind == "hedge" else "NO_DAILY_CHILD")
            )
        result.append(
            (
                symbol,
                None if symbol in unknown else pos,
                None if symbol in unknown else pending,
                left,
                target,
                state,
                note,
            )
        )
    return result


class LiveDisplay:
    def __init__(self, *, color=False, emit=None, intents=(), strategy_fallback=None):
        self.color = color
        self.emit = emit or (lambda line: print(line, flush=True))
        self.seen_execs = set()
        self.last_summary = None
        self.last_summary_at = None
        self.last_market = None
        self.intents = {i.symbol: i for i in intents}
        self.strategy_fallback = strategy_fallback

    def paint(self, text, style):
        return f"\x1b[{style}m{text}\x1b[0m" if self.color else text

    def event(self, label, text, style):
        self.emit(f"  {self.paint(f'{label:<9}', style)} {text}")

    def sending(self, ref, order, symbol):
        self.event(
            "SEND",
            f"{order.action} {order.totalQuantity} {symbol} @ {order.lmtPrice}  "
            f"account={order.account}  ref={ref}",
            "1;36",
        )

    def accepted(self, symbol, order):
        self.event(
            "IB ACK",
            f"{symbol}  {order['status']}  permId={order.get('perm_id', '-')}  ref={order['order_ref']}",
            "1;34",
        )

    def fills(self, executions, *, owns):
        for execution in executions:
            key = execution.get("exec_id")
            if not key or key in self.seen_execs or not owns(execution):
                continue
            self.seen_execs.add(key)
            side = {"BOT": "BUY", "SLD": "SELL"}.get(
                execution["side"], execution["side"]
            )
            quantity = format(Decimal(execution["shares"]), "f")
            if "." in quantity:
                quantity = quantity.rstrip("0").rstrip(".")
            self.event(
                "FILL",
                f"{side} {quantity} {execution['symbol']} @ {execution['price']}  "
                f"permId={execution['perm_id']}  execId={key}  {execution['at']}",
                "1;32",
            )

    def snapshot(self, local, book, account, rows, *, hedge_preview=None, quotes=None):
        counts = (len(account["open_orders"]), len(account["executions"]))
        summary = (counts, None if rows is None else tuple(rows), hedge_preview)
        changed = summary != self.last_summary
        if not changed and (local - self.last_summary_at).total_seconds() < 15:
            return
        market = (
            None
            if quotes is None or rows is None
            else {
                row[0]: position_market(
                    local,
                    self.intents.get(row[0]),
                    row[1],
                    quotes.get(row[0], {}),
                    account["executions"],
                )
                for row in rows
            }
        )
        market_changed = market != self.last_market
        self.last_market = market
        self.last_summary, self.last_summary_at = summary, local
        self.emit(
            f"{local:%H:%M:%S %Z} | {book.upper()} | "
            f"{counts[0]} working | {counts[1]} visible executions"
        )
        if not changed and not market_changed:
            return
        if rows is None:
            self.emit("  Holdings bridge unavailable: incomplete IB snapshot.")
            return
        styles = {
            "READY": "1;92",
            "WAIT_OPEN": "1;96",
            "ATTEMPTED": "36",
            "BLOCKED_QUOTE": "1;93",
            "PRICE_COLLAR": "1;93",
            "SKIP_SMALL_REBALANCE": "2",
            "APPROVAL_NOT_USED": "35",
            "BLOCKED": "33",
            "RECONCILE": "1;91",
            "AT_TARGET": "2",
            "WORKING": "1;96",
            "HEDGE_DEFERRED": "1;96",
            "MANUAL_ONLY": "1;95",
        }

        def qty(value):
            return "?" if value is None else format(Decimal(value).normalize(), "f")

        status_width = 24
        fixed_widths = (7, 6, 7, 6, 6, 10, status_width)
        market_widths = (8, 8, 9, 19, 11)
        market_headers = ("PREV", "OPEN", "LAST", "BID / ASK", "DAY PNL~")
        columns = get_terminal_size(fallback=(125, 24)).columns
        inline_market = market is not None and columns >= sum(
            fixed_widths + market_widths
        ) + 40 + len("REASON")
        if inline_market:
            fixed_widths += market_widths
        remaining = columns - sum(fixed_widths) - (3 * (len(fixed_widths) + 1) + 1)
        reason_width = min(3 * status_width, max(len("REASON"), remaining))
        widths = (*fixed_widths, reason_width)
        table_width = sum(widths) + 3 * len(widths) + 1

        def frame(value):
            return self.paint(value, "2;90")

        def border(pattern, widths):
            return frame(
                pattern[0] + pattern[1].join("─" * (w + 2) for w in widths) + pattern[2]
            )

        top, separator, bottom = (border(p, widths) for p in ("┌┬┐", "├┼┤", "└┴┘"))

        def line(cells, color_cells=None, *, cell_widths=widths, numeric=range(1, 6)):
            color_cells = color_cells or {}
            values = []
            for index, (value, width) in enumerate(
                zip(cells, cell_widths, strict=True)
            ):
                padded = value.rjust(width) if index in numeric else value.ljust(width)
                values.append(
                    self.paint(padded, color_cells[index])
                    if index in color_cells
                    else padded
                )
            edge = frame("│")
            return f"{edge} " + f" {edge} ".join(values) + f" {edge}"

        def market_cells(symbol):
            row = market[symbol]

            def px(value):
                if value is None:
                    return "—"
                whole, _, fraction = format(value, "f").partition(".")
                return f"{whole}.{fraction[:4].rstrip('0').ljust(2, '0')}"

            def flagged(value, fresh):
                return px(value) + ("*" if value is not None and not fresh else "")

            pnl = row["pnl"]
            cells = (
                px(row["close"]),
                px(row["open"]),
                flagged(row["last"], row["last_fresh"]),
                f"{px(row['bid'])}/{px(row['ask'])}"
                + (
                    "*"
                    if not row["quotes_fresh"] and (row["bid"] or row["ask"])
                    else ""
                ),
                "—" if pnl is None else f"{pnl:+,.2f}",
            )
            style = (
                "1;92"
                if pnl is not None and pnl > 0
                else "1;91"
                if pnl is not None and pnl < 0
                else "2"
            )
            return cells, style

        table = [
            top,
            line(
                (
                    "SYMBOL",
                    "HELD",
                    "PENDING",
                    "LEFT",
                    "TARGET",
                    "|REF USD|",
                    "STATUS",
                    *(market_headers if inline_market else ()),
                    "REASON",
                )
            ),
            separator,
        ]
        display_order = []
        for group, members in inventory_groups(
            rows, self.intents, book=book, strategy_fallback=self.strategy_fallback
        ):
            if len(table) > 3:
                table.append(separator)
            table.append(
                frame("│")
                + " "
                + self.paint(f"{group:<{table_width - 4}}", "1;96")
                + " "
                + frame("│")
            )
            for side, exposure, row, additional in members:
                symbol, held, pending, left, target, state, note = row
                display_order.append(symbol)
                if additional:
                    note = " · ".join(
                        filter(
                            None,
                            (
                                note,
                                ("for " if group == "Hedges" else "shared with ")
                                + ", ".join(additional),
                            ),
                        )
                    )
                note = " ".join(note.split())
                if len(note) > reason_width:
                    note = note[: reason_width - 1].rstrip() + "…"
                market_fields, pnl_style = (
                    market_cells(symbol) if inline_market else ((), None)
                )
                colors = {
                    0: "1" if state != "AT_TARGET" else "2",
                    1: {"Long": "92", "Short": "95"}.get(side, "2"),
                    2: "1;96" if pending else "2",
                    3: "1;93" if left else "2",
                    6: styles.get(state, "33"),
                }
                if pnl_style:
                    colors[11] = pnl_style
                table.append(
                    line(
                        (
                            symbol,
                            qty(held),
                            qty(pending),
                            qty(left),
                            qty(target),
                            "—" if exposure is None else f"{exposure:,.2f}",
                            state,
                            *market_fields,
                            note,
                        ),
                        colors,
                        numeric=(*range(1, 6), *range(7, 12))
                        if inline_market
                        else range(1, 6),
                    )
                )
        self.emit("\n".join([*table, bottom]))
        if market is not None and not inline_market:
            small = (7, *market_widths)
            price_table = [
                border("┌┬┐", small),
                line(("SYMBOL", *market_headers), cell_widths=small),
                border("├┼┤", small),
            ]
            for symbol in display_order:
                fields, pnl_style = market_cells(symbol)
                price_table.append(
                    line((symbol, *fields), {5: pnl_style}, cell_widths=small)
                )
            self.emit("\n".join([*price_table, border("└┴┘", small)]))
        if market is not None:
            self.emit(
                "  DAY PNL~: gross USD estimate, before fees/dividends. * Stale, unverified or blocked quote."
            )
        if isinstance(hedge_preview, str):
            self.event("XME EST", f"unavailable: {hedge_preview}", "33")
        elif hedge_preview is not None:
            held, projected, names = hedge_preview
            self.event("XME EST", "Package betas / prior closes; not sent", "36")
            self.emit(
                f"            Current stock fills: target {held[0]:+d}, XME left {held[1]:+d}"
            )
            if names:
                self.emit(
                    f"            If {' + '.join(names)} pending fill: "
                    f"target {projected[0]:+d}, XME left {projected[1]:+d}"
                )
