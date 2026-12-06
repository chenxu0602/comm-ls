"""Safety previews, read-only observations and explicit one-share live probes."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .journal import Journal
from .planner import BOOKS, load_package, number, plan


def _passive_preview_limit(row, quote):
    if row["status"] not in {"PREVIEW_ONLY", "REQUIRES_HUMAN_CONFIRMATION"}:
        return None
    if not quote.get("quote_checks_pass") or quote.get("min_tick") is None:
        return None
    bid, ask = number(quote["bid"]), number(quote["ask"])
    if bid >= ask:
        return None
    return str(bid if int(row["remaining"]) > 0 else ask)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state", type=Path, default=Path(".execution-local/journal.sqlite3")
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("pause", "resume", "status"):
        p = sub.add_parser(command)
        p.add_argument("--book", choices=[*BOOKS, "all"], default="all")
    preview = sub.add_parser("preview")
    preview.add_argument("--book", choices=BOOKS, required=True)
    preview.add_argument("--package", type=Path, required=True)
    preview.add_argument("--date", required=True)
    preview.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        help="Offline fixture; NOT an authenticated broker connection",
    )
    preview.add_argument(
        "--exceptions", type=Path, help="Reviewed symbol->exit/risk reason JSON"
    )
    preview.add_argument("--brief", action="store_true")
    demo = sub.add_parser("demo")
    demo.add_argument("--book", choices=BOOKS, required=True)
    demo.add_argument("--package", type=Path, required=True)
    demo.add_argument("--date", required=True)
    demo.add_argument("--brief", action="store_true")
    inspect = sub.add_parser(
        "inspect-ib", help="Read-only localhost IB observation; NEVER submits orders"
    )
    inspect.add_argument("--book", choices=[*BOOKS, "all"], default="all")
    inspect.add_argument("--port", type=int, default=4001)
    inspect.add_argument("--client-id", type=int, default=73)
    inspect.add_argument("--seconds", type=float, default=12)
    inspect.add_argument("--timeout", type=float, default=8)
    inspect.add_argument(
        "--symbols", nargs="+", default=["SPY", "XLE", "XME", "BHP", "MSTR"]
    )
    inspect.add_argument("--brief", action="store_true")
    live_preview = sub.add_parser(
        "preview-ib",
        help="Read-only IB snapshot reconciled against one formal target package; NEVER submits",
    )
    live_preview.add_argument("--book", choices=BOOKS, required=True)
    live_preview.add_argument("--package", type=Path, required=True)
    live_preview.add_argument("--date", required=True)
    live_preview.add_argument("--port", type=int, default=7496)
    live_preview.add_argument("--client-id", type=int, default=73)
    live_preview.add_argument("--timeout", type=float, default=8)
    live_preview.add_argument(
        "--session-open",
        action="store_true",
        help="Operator assertion that this book's regular session is currently open; classification only",
    )
    live_preview.add_argument("--brief", action="store_true")
    live_preview.add_argument(
        "--watch",
        type=float,
        metavar="SECONDS",
        help="Keep one read-only subscription; print a dry-run plan every 1–60 seconds",
    )
    live_preview.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default="auto",
        help="Watcher table colors (auto: interactive terminal only)",
    )
    simulation = sub.add_parser(
        "simulate-orders",
        help="Local fake account-scoped submit/cancel tests, NOT IB paper/live",
    )
    daily = sub.add_parser(
        "submit-daily-stock",
        help="LIVE: submit one stock child from a formal daily package",
    )
    daily.add_argument("--book", choices=BOOKS, required=True)
    daily.add_argument("--package", type=Path, required=True)
    daily.add_argument("--date", required=True)
    daily.add_argument("--symbol", required=True)
    daily.add_argument("--port", type=int, choices=[7496, 4001], default=7496)
    daily.add_argument(
        "--confirm", required=True, help='Exact "LIVE ACCOUNT YYYY-MM-DD SYMBOL"'
    )
    daily.add_argument(
        "--exclusive-account-control", action="store_true", required=True
    )
    queue = sub.add_parser(
        "run-daily-stocks",
        help="LIVE: automatically submit eligible daily stock children for one account",
    )
    queue.add_argument("--book", choices=BOOKS, required=True)
    queue.add_argument("--package", type=Path, required=True)
    queue.add_argument("--date", required=True)
    queue.add_argument("--port", type=int, choices=[7496, 4001], default=7496)
    queue.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    queue.add_argument(
        "--confirm", required=True, help='Exact "LIVE ACCOUNT YYYY-MM-DD ALL STOCKS"'
    )
    queue.add_argument(
        "--exclusive-account-control", action="store_true", required=True
    )
    simulation.add_argument(
        "--sim-state", type=Path, default=Path(".execution-local/sim-orders.sqlite3")
    )
    simulation.add_argument("--book", choices=["crypto", "main"], default="crypto")
    prepare = sub.add_parser(
        "prepare-crypto-test",
        help="Read-only candidate for future BUY1 cover test; NEVER submits",
    )
    prepare.add_argument("--symbol", choices=["COIN", "MSTR"], required=True)
    prepare.add_argument("--port", type=int, default=4001)
    prepare.add_argument("--client-id", type=int, default=74)
    submit = sub.add_parser(
        "submit-crypto-test",
        help="REAL BUY1 cover followed by bounded cancel; explicit approval required",
    )
    submit.add_argument("--intent-id", required=True)
    submit.add_argument(
        "--port",
        type=int,
        choices=[4001, 7496],
        help="Must match draft; default uses draft port",
    )
    submit.add_argument("--digest", required=True)
    submit.add_argument("--confirm", required=True)
    submit.add_argument("--accept-fill-risk", action="store_true", required=True)
    submit.add_argument(
        "--exclusive-account-control", action="store_true", required=True
    )
    recovery = sub.add_parser(
        "recover-crypto-test",
        help="Inspect a recorded probe; optional cancel of that exact owned order only",
    )
    recovery.add_argument("--intent-id", required=True)
    recovery.add_argument(
        "--port",
        type=int,
        choices=[4001, 7496],
        help="Must match recorded attempt; default uses recorded port",
    )
    recovery.add_argument("--cancel", action="store_true")
    check = sub.add_parser(
        "check-crypto-test",
        help="READ-ONLY same-path preflight diagnosis; never submits, even for expired drafts",
    )
    check.add_argument("--intent-id", required=True)
    check.add_argument("--port", type=int, choices=[4001, 7496])
    args = parser.parse_args()
    if (
        args.command in {"submit-daily-stock", "run-daily-stocks"}
        and args.state.resolve() != Path(".execution-local/journal.sqlite3").resolve()
    ):
        parser.error("Live daily submission requires the default persistent journal")
    if args.command == "preview-ib" and args.watch is not None and args.session_open:
        parser.error("--watch simulates the session gate; omit --session-open")
    journal = Journal(args.state)
    try:
        if args.command == "run-daily-stocks":
            import asyncio
            from .daily_submit import run_daily_stocks
            from .watch_display import color_enabled

            package = load_package(args.package, book=args.book, day=args.date)
            journal.register(package)
            try:
                asyncio.run(
                    run_daily_stocks(
                        journal,
                        package,
                        args.package,
                        port=args.port,
                        confirm=args.confirm,
                        color=color_enabled(args.color, sys.stdout),
                    )
                )
            except KeyboardInterrupt:
                print(
                    "Runner stopped. Check TWS: any submitted DAY orders may remain active."
                )
            return
        if args.command == "submit-daily-stock":
            import asyncio

            from .daily_submit import submit_daily_stock

            package = load_package(args.package, book=args.book, day=args.date)
            journal.register(package)
            result = asyncio.run(
                submit_daily_stock(
                    journal,
                    package,
                    args.package,
                    symbol=args.symbol,
                    port=args.port,
                    confirm=args.confirm,
                )
            )
            print(json.dumps(result, indent=2))
            return
        if args.command in {
            "submit-crypto-test",
            "recover-crypto-test",
            "check-crypto-test",
        }:
            import asyncio
            from .live_probe import (
                IBProbeTransport,
                ProbeStore,
                confirmation,
                recover_probe,
                submit_and_cancel,
            )
            from .live_test_gate import validate_draft

            store = ProbeStore(journal)
            if args.command == "check-crypto-test":
                diagnostic_draft = journal.load_test_draft(args.intent_id)
                port = diagnostic_draft["payload"].get("broker_port", 4001)
                if args.port is not None and args.port != port:
                    raise ValueError(
                        "Requested port differs from recorded draft; no connection made"
                    )

                async def diagnose():
                    async with IBProbeTransport(port=port) as transport:
                        await transport.preflight(diagnostic_draft["payload"])

                asyncio.run(diagnose())
                print(
                    json.dumps(
                        dict(
                            mode="READ_ONLY_PREFLIGHT_DIAGNOSIS",
                            broker_port=port,
                            can_submit_to_ib=False,
                            preflight_pass=True,
                            warning="New snapshot only; not an approval or evidence of previous quote state. Draft expiry is not extended.",
                        )
                    )
                )
                return
            if args.command == "submit-crypto-test":
                draft = journal.load_test_draft(args.intent_id)
                payload = validate_draft(draft, now=datetime.now(timezone.utc))
                if args.digest != draft["digest"] or args.confirm != confirmation(
                    payload
                ):
                    raise ValueError(
                        "Exact draft digest and order confirmation required"
                    )
                if not journal.paused("crypto"):
                    raise ValueError("Pause Crypto before this isolated probe")
                store.ensure_new(args.intent_id)
                port = payload.get("broker_port", 4001)
            else:
                port = store.get(args.intent_id)["broker_port"]
            if args.port is not None and args.port != port:
                raise ValueError(
                    "Requested port differs from draft/recorded attempt; no connection made"
                )

            async def run_probe():
                async with IBProbeTransport(port=port) as transport:
                    if args.command == "submit-crypto-test":
                        return await submit_and_cancel(
                            draft,
                            store=store,
                            transport=transport,
                            digest_confirmation=args.digest,
                            text_confirmation=args.confirm,
                            accept_fill_risk=args.accept_fill_risk,
                            exclusive_account_control=args.exclusive_account_control,
                        )
                    return await recover_probe(
                        args.intent_id,
                        store=store,
                        transport=transport,
                        cancel=args.cancel,
                    )

            result = asyncio.run(run_probe())
            print(
                json.dumps(dict(mode="LIVE_CRYPTO_ONE_SHARE_PROBE", **result), indent=2)
            )
            if result["needs_manual_review"]:
                raise ValueError(
                    "UNKNOWN: inspect Gateway; do not resend or start another probe"
                )
            return
        if args.command == "prepare-crypto-test":
            import asyncio
            from .live_test_gate import prepare_readonly

            draft = asyncio.run(
                prepare_readonly(
                    symbol=args.symbol, port=args.port, client_id=args.client_id
                )
            )
            journal.record_test_draft(draft)
            print(json.dumps(draft, indent=2, allow_nan=False))
            return
        if args.command == "simulate-orders":
            from .sim_orders import run_scenarios

            print(
                json.dumps(
                    dict(
                        mode="LOCAL_ORDER_SIMULATION",
                        ib_connected=False,
                        can_submit_to_ib=False,
                        scenarios=run_scenarios(args.sim_state, book=args.book),
                    ),
                    indent=2,
                )
            )
            return
        if args.command == "inspect-ib":
            from .ib_readonly import inspect_readonly

            observation = inspect_readonly(
                port=args.port,
                client_id=args.client_id,
                seconds=args.seconds,
                timeout=args.timeout,
                symbols=tuple(args.symbols),
                books=tuple(BOOKS) if args.book == "all" else (args.book,),
            )
            for book, account in observation["accounts"].items():
                journal.record_observation(
                    book,
                    dict(
                        account=account,
                        quotes=observation["quotes"],
                        observed_at=observation["observed_at"],
                        request_failures=observation["request_failures"],
                        api_messages=observation["api_messages"],
                        can_submit=False,
                        reconciled=False,
                    ),
                )
            if args.brief:
                print(
                    "IB READ-ONLY; can_submit=False; reconciled=False; no orders changed"
                )
                print(observation["visibility_warning"])
                for book, account in observation["accounts"].items():
                    print(
                        f"{book}: {account['account']} positions={len(account['positions'])} "
                        f"API-visible working={len(account['open_orders'])} executions={len(account['executions'])}"
                    )
                print(
                    "symbol   bid          ask          last         spread_bps quote_checks"
                )
                for q in observation["quotes"]:
                    spread = (
                        f"{q['spread_bps']:.1f}" if q["spread_bps"] is not None else "-"
                    )
                    print(
                        f"{q['symbol']:8} {str(q['bid']):12} {str(q['ask']):12} "
                        f"{str(q['last']):12} {spread:10} "
                        f"{','.join(q['quote_reasons']) or 'PASS (not trade permission)'}"
                    )
                if observation["request_failures"]:
                    print(
                        "INCOMPLETE REQUESTS:",
                        json.dumps(observation["request_failures"]),
                    )
            else:
                print(json.dumps(observation, indent=2, allow_nan=False))
            if observation["request_failures"] or not observation["connected"]:
                raise ValueError(
                    "Read-only observation incomplete; inspect failures before use"
                )
            return
        if args.command == "preview-ib":
            import asyncio
            from contextlib import aclosing
            from zoneinfo import ZoneInfo

            from .ib_readonly import collect_readonly, observe_readonly
            from .watch_display import color_enabled, watch_table

            package = load_package(args.package, book=args.book, day=args.date)
            journal.register(package)
            symbols = tuple(i.symbol for i in package.intents)
            options = dict(
                port=args.port,
                client_id=args.client_id,
                seconds=0,
                timeout=args.timeout,
                symbols=symbols,
                books=(args.book,),
            )

            def render(observation):
                if args.watch is None:
                    journal.record_observation(args.book, observation)
                if not observation["connected"]:
                    raise ValueError("IB connection lost during read-only preview")
                failures = [
                    failure
                    for failure in observation["request_failures"]
                    if args.watch is None
                    or not failure["request"].startswith("qualify:")
                ]
                if failures:
                    raise ValueError(
                        "Incomplete IB snapshot; no plan produced: "
                        + json.dumps(failures)
                    )
                account = observation["accounts"][args.book]
                quotes = {}
                for quote in observation["quotes"]:
                    # A quote is usable only when the adapter validated both sides,
                    # sizes, real-time type, freshness, spread and minimum tick.
                    bid_time = quote["bid_received_at"]
                    ask_time = quote["ask_received_at"]
                    valid = quote["quote_checks_pass"] and bid_time and ask_time
                    quote_time = min(bid_time, ask_time) if valid else None
                    quotes[quote["symbol"]] = dict(
                        bid=quote["bid"] if valid else None,
                        ask=quote["ask"] if valid else None,
                        as_of=quote_time,
                        data_type="live" if valid else "unusable",
                        quote_reasons=quote["quote_reasons"],
                    )
                positions = {}
                for position in account["positions"]:
                    symbol = position["symbol"]
                    if symbol in positions:
                        raise ValueError(
                            f"Multiple IB position rows for {symbol}; manual reconciliation required"
                        )
                    positions[symbol] = position["quantity"]
                open_orders = []
                for order in account["open_orders"]:
                    remaining = number(order["remaining"])
                    signed = remaining if order["action"] == "BUY" else -remaining
                    open_orders.append(
                        dict(
                            id=str(order["perm_id"] or order["order_id"]),
                            account=order["account"],
                            symbol=order["symbol"],
                            remaining_signed=str(signed),
                            limit_price=order["limit_price"],
                            status=order["status"],
                        )
                    )
                now = datetime.now(timezone.utc)
                snapshot = dict(
                    account=package.account,
                    session_date=package.day,
                    as_of=observation["observed_at"],
                    complete=True,
                    session_open=args.watch is not None or args.session_open,
                    positions=positions,
                    open_orders=open_orders,
                    quotes=quotes,
                )
                report = plan(
                    package,
                    snapshot,
                    now=now,
                    paused=journal.paused(args.book),
                )
                if args.watch is not None:
                    now_et = now.astimezone(ZoneInfo("America/New_York"))
                    by_symbol = {q["symbol"]: q for q in observation["quotes"]}
                    print(
                        f"\n{now_et:%H:%M:%S %Z} | {args.book.upper()} | READ ONLY | "
                        f"positions={len(positions)} working={len(open_orders)} "
                        f"executions={len(account['executions'])} "
                        f"quotes_pass={sum(q['quote_checks_pass'] for q in by_symbol.values())}/{len(symbols)} "
                        f"paused={journal.paused(args.book)}",
                        flush=True,
                    )
                    display_rows = []
                    for row in report:
                        if not (int(row["remaining"]) or int(row["working"])):
                            continue
                        q = by_symbol.get(row["symbol"], {})
                        price = _passive_preview_limit(row, q)
                        notes = list(q.get("quote_reasons", ()))
                        if not q:
                            notes.append("NO_SUBSCRIBED_QUOTE")
                        elif price is None and row["status"] in {
                            "PREVIEW_ONLY",
                            "REQUIRES_HUMAN_CONFIRMATION",
                        }:
                            notes.append(
                                "no passive limit (missing tick or locked quote)"
                            )
                        display_rows.append((row, q, price, notes))
                    print(
                        watch_table(
                            display_rows, color=color_enabled(args.color, sys.stdout)
                        ),
                        flush=True,
                    )
                    return
                journal.record_preview(package, report)
                if args.brief:
                    print(
                        f"{args.book}: READ-ONLY IB PREVIEW; can_submit=False; "
                        f"paused={journal.paused(args.book)}; session_open_asserted={args.session_open}"
                    )
                    print(observation["visibility_warning"])
                    print(
                        "symbol   current desired pending delta USD        warning >1000-approval status"
                    )
                    for row in report:
                        print(
                            f"{row['symbol']:8} {row['current']:7} {row['desired']:7} {row['working']:7} "
                            f"{row['remaining']:5} {row['notional_usd'] or '-':10} "
                            f"{str(row['warning']):7} {str(row['requires_confirmation']):14} {row['status']}"
                        )
                    for quote in observation["quotes"]:
                        if quote["quote_reasons"]:
                            print(
                                f"QUOTE BLOCK {quote['symbol']}: {','.join(quote['quote_reasons'])}"
                            )
                else:
                    print(
                        json.dumps(
                            dict(
                                mode="READ_ONLY_IB_PREVIEW",
                                can_submit=False,
                                reconciled=False,
                                package_digest=package.digest,
                                book=package.book,
                                account=package.account,
                                date=package.day,
                                paused=journal.paused(args.book),
                                session_open_asserted=args.session_open,
                                visibility_warning=observation["visibility_warning"],
                                rows=report,
                            ),
                            indent=2,
                        )
                    )

            if args.watch is None:
                render(asyncio.run(collect_readonly(**options, quote_wait_seconds=8)))
            else:
                print(
                    f"{args.book} {package.day}: READ-ONLY WATCH; no orders can be sent. "
                    "Session gate simulated; passive limits indicative. "
                    "Account snapshots are API-visible only, not atomic or complete.",
                    flush=True,
                )

                async def watch():
                    async with aclosing(
                        observe_readonly(
                            **options,
                            interval=args.watch,
                            progress=lambda message: print(message, flush=True),
                        )
                    ) as observations:
                        async for observation in observations:
                            try:
                                render(observation)
                            except ValueError as exc:
                                print(f"{args.book}: PLAN BLOCKED: {exc}", flush=True)
                                if not observation["connected"]:
                                    break

                try:
                    asyncio.run(watch())
                except KeyboardInterrupt:
                    print(f"{args.book}: read-only watch stopped; no orders changed.")
            return
        if args.command in {"pause", "resume", "status"}:
            books = BOOKS if args.book == "all" else [args.book]
            for book in books:
                if args.command != "status":
                    journal.set_paused(book, args.command == "pause")
                print(
                    json.dumps(
                        dict(
                            book=book, paused=journal.paused(book), mode="OFFLINE_ONLY"
                        )
                    )
                )
            return
        package = load_package(args.package, book=args.book, day=args.date)
        journal.register(package)
        if args.command == "demo":
            # Synthetic previous-close quotes, explicitly labeled and never usable
            # for submission. A demo may replay an old date, never a preview.
            now = datetime.fromisoformat(args.date + "T15:00:00+00:00")
            snapshot = dict(
                account=package.account,
                session_date=package.day,
                as_of=now.isoformat(),
                complete=True,
                session_open=True,
                positions={i.symbol: i.opening for i in package.intents},
                open_orders=[],
                quotes={
                    i.symbol: dict(
                        bid=str(i.previous_close),
                        ask=str(i.previous_close),
                        as_of=now.isoformat(),
                        data_type="live",
                    )
                    for i in package.intents
                },
            )
            exceptions = {}
        else:
            now = datetime.now(timezone.utc)
            snapshot = json.loads(args.snapshot.read_text())
            exceptions = (
                json.loads(args.exceptions.read_text()) if args.exceptions else {}
            )
        report = plan(
            package,
            snapshot,
            now=now,
            paused=journal.paused(args.book),
            exceptions=exceptions,
        )
        journal.record_preview(package, report)
        if args.brief:
            print(
                f"{args.book}: OFFLINE ONLY; can_submit=False; paused={journal.paused(args.book)}"
            )
            if args.command == "demo":
                print(
                    "SYNTHETIC previous-close quotes and opening inventory; NOT live broker data"
                )
            print(
                "symbol   current desired pending delta USD        warning >1000-approval status"
            )
            for row in report:
                if row["status"] == "NO_TRADE":
                    continue
                print(
                    f"{row['symbol']:8} {row['current']:7} {row['desired']:7} {row['working']:7} "
                    f"{row['remaining']:5} {row['notional_usd'] or '-':10} "
                    f"{str(row['warning']):7} {str(row['requires_confirmation']):14} {row['status']}"
                )
            return
        print(
            json.dumps(
                dict(
                    mode="SYNTHETIC_DEMO"
                    if args.command == "demo"
                    else "OFFLINE_PREVIEW",
                    can_submit=False,
                    package_digest=package.digest,
                    book=package.book,
                    account=package.account,
                    date=package.day,
                    paused=journal.paused(args.book),
                    rows=report,
                ),
                indent=2,
            )
        )
    finally:
        journal.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, TimeoutError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        sys.exit(2)
