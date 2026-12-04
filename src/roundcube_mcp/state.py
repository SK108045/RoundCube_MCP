"""Small persistent store for safe outbound-email retries."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class IdempotencyStore:
    """Prevent a repeated tool call from blindly submitting the same email twice.

    SMTP cannot provide exactly-once delivery. A request is marked as in-progress
    before SMTP submission and is left uncertain if the process cannot prove the
    final outcome. An uncertain key is never automatically submitted again.
    """

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS outbound_requests (
                    idempotency_key TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def claim(self, key: str) -> dict[str, Any] | None:
        """Reserve a key, or return an already-completed result."""
        normalized = key.strip()
        if not 8 <= len(normalized) <= 200:
            raise ValueError("idempotency_key must contain between 8 and 200 characters.")

        now = self._now()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status, result_json FROM outbound_requests WHERE idempotency_key = ?",
                (normalized,),
            ).fetchone()

            if row is not None:
                if row["status"] == "accepted" and row["result_json"]:
                    result = json.loads(row["result_json"])
                    result["duplicate_request"] = True
                    return result
                raise RuntimeError(
                    "This idempotency key was already attempted and its outcome is not "
                    "safe to retry automatically. Check the Sent folder before creating "
                    "a new key and retrying."
                )

            connection.execute(
                """
                INSERT INTO outbound_requests
                    (idempotency_key, status, created_at, updated_at)
                VALUES (?, 'in_progress', ?, ?)
                """,
                (normalized, now, now),
            )
        return None

    def mark_accepted(self, key: str, result: dict[str, Any]) -> None:
        now = self._now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE outbound_requests
                SET status = 'accepted', result_json = ?, error = NULL, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (json.dumps(result, ensure_ascii=False), now, key.strip()),
            )

    def mark_uncertain(self, key: str, error: str) -> None:
        now = self._now()
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE outbound_requests
                SET status = 'uncertain', error = ?, updated_at = ?
                WHERE idempotency_key = ?
                """,
                (error[:1000], now, key.strip()),
            )
