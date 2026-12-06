"""Machine-local preview journal. Never commit this database to Git."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .planner import BOOKS, Package


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=5)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                book TEXT PRIMARY KEY, paused INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS packages (
                book TEXT, day TEXT, digest TEXT, PRIMARY KEY(book, day));
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, at TEXT NOT NULL, book TEXT NOT NULL,
                kind TEXT NOT NULL, payload TEXT NOT NULL);
        """)
        with self.db:
            for book in BOOKS:
                self.db.execute(
                    "INSERT OR IGNORE INTO accounts(book) VALUES (?)", (book,)
                )

    def close(self):
        self.db.close()

    def paused(self, book: str) -> bool:
        if book not in BOOKS:
            raise ValueError("Unknown book")
        return bool(
            self.db.execute(
                "SELECT paused FROM accounts WHERE book=?", (book,)
            ).fetchone()[0]
        )

    def _event(self, book: str, kind: str, payload):
        self.db.execute(
            "INSERT INTO events(at,book,kind,payload) VALUES (?,?,?,?)",
            (
                datetime.now(timezone.utc).isoformat(),
                book,
                kind,
                json.dumps(payload, sort_keys=True),
            ),
        )

    def set_paused(self, book: str, paused: bool):
        if book not in BOOKS:
            raise ValueError("Unknown book")
        with self.db:
            self.db.execute(
                "UPDATE accounts SET paused=? WHERE book=?", (int(paused), book)
            )
            self._event(book, "pause" if paused else "resume_offline_preview", {})

    def register(self, package: Package):
        # Serialize registration so a concurrent process cannot silently replace
        # the first observed revision. Revision approvals are a future feature.
        try:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.db.execute(
                "SELECT digest FROM packages WHERE book=? AND day=?",
                (package.book, package.day),
            ).fetchone()
            if previous and previous[0] != package.digest:
                raise ValueError(
                    "Package revision changed; phase 1 requires manual review, not automatic replacement"
                )
            self.db.execute(
                "INSERT OR IGNORE INTO packages VALUES (?,?,?)",
                (package.book, package.day, package.digest),
            )
            self._event(
                package.book,
                "package_observed",
                {"day": package.day, "digest": package.digest},
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def record_preview(self, package: Package, report: list[dict]):
        with self.db:
            self._event(
                package.book,
                "offline_preview",
                {"day": package.day, "digest": package.digest, "report": report},
            )

    def record_observation(self, book: str, observation: dict):
        if book not in BOOKS:
            raise ValueError("Unknown book")
        with self.db:
            self._event(book, "ib_readonly_observation", observation)

    def record_test_draft(self, draft: dict):
        # Event only: not an approval record and never a pending broker order.
        from .live_test_gate import ACCOUNT

        if (
            draft["payload"]["account"] != ACCOUNT
            or draft["payload"]["book"] != "crypto"
        ):
            raise ValueError("Wrong live-test draft account")
        with self.db:
            self._event("crypto", "live_test_draft_not_approved", draft)

    def load_test_draft(self, intent_id: str) -> dict:
        matches = []
        for (payload,) in self.db.execute(
            "SELECT payload FROM events WHERE book='crypto' AND kind='live_test_draft_not_approved'"
        ):
            draft = json.loads(payload)
            if draft["payload"]["intent_id"] == intent_id:
                matches.append(draft)
        if len(matches) != 1:
            raise ValueError("Expected one locally recorded draft for this intent ID")
        return matches[0]
