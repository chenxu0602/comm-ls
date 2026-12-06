"""Fail-closed operator confirmation for unusually large children."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from decimal import Decimal

from .planner import number, shares


APPROVAL_THRESHOLD_USD = Decimal("1000")


def approval_digest(*, package_digest: str, order: dict) -> str:
    """Bind approval to the formal package and exact account/child/order price."""
    fields = {
        key: order[key]
        for key in (
            "account",
            "symbol",
            "action",
            "quantity",
            "limit_price",
            "notional_usd",
        )
    }
    fields["quantity"] = shares(fields["quantity"])
    fields["limit_price"] = str(number(fields["limit_price"]))
    fields["notional_usd"] = str(number(fields["notional_usd"]))
    fields["package_digest"] = package_digest
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def macos_dialog(*, title: str, message: str, timeout_seconds: int = 90) -> bool:
    """Show a local macOS confirmation. Any unavailable/ambiguous UI denies."""
    if sys.platform != "darwin":
        return False
    # Tickers and order values are incorporated as an AppleScript literal, not
    # passed through a shell. Quotes/newlines are escaped before invocation.
    literal = (
        message.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", "\\n")
    )
    title_literal = title.replace("\\", "\\\\").replace('"', '\\"')
    script = (
        f'try\nset resultRecord to display dialog "{literal}" '
        f'with title "{title_literal}" buttons {{"Cancel", "Approve"}} '
        f'default button "Cancel" giving up after {int(timeout_seconds)}\n'
        'if gave up of resultRecord then return "TIMEOUT"\n'
        'return button returned of resultRecord\n'
        'on error\nreturn "CANCEL"\nend try'
    )
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout_seconds + 10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.stdout.strip() == "Approve"


def request_large_order_approval(
    *, package_digest: str, order: dict, confirm=macos_dialog
) -> dict:
    """Prompt once for >$1k children; no TTY/UI means automatic denial."""
    quantity = shares(order["quantity"])
    notional = number(order["notional_usd"])
    if quantity <= 0 or order["action"] not in {"BUY", "SELL"} or notional <= 0:
        raise ValueError("Invalid order approval payload")
    digest = approval_digest(package_digest=package_digest, order=order)
    if notional <= APPROVAL_THRESHOLD_USD:
        return dict(approved=True, reason="below_threshold", digest=digest)
    message = (
        f"Approve live order?\n\n"
        f"Account: {order['account']}\n"
        f"{order['action']} {quantity} {order['symbol']}\n"
        f"Limit: ${number(order['limit_price']):,.2f}\n"
        f"Notional: ${notional:,.2f}\n\n"
        f"Package/order approval hash:\n{digest}\n\n"
        "This submits a real order. Cancel only if you have reviewed the details."
    )
    approved = bool(
        confirm(
            title="comm-ls live order approval",
            message=message,
            timeout_seconds=90,
        )
    )
    return dict(
        approved=approved,
        reason="operator_approved" if approved else "operator_denied_or_ui_unavailable",
        digest=digest,
    )
