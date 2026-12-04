from pathlib import Path

import pytest

from roundcube_mcp.state import IdempotencyStore


def test_idempotency_key_returns_saved_result_for_repeated_success(tmp_path: Path):
    store = IdempotencyStore(tmp_path / "state.sqlite3")
    assert store.claim("request-0001") is None

    result = {
        "success": True,
        "status": "accepted_by_smtp",
        "message_id": "<abc@example.com>",
    }
    store.mark_accepted("request-0001", result)

    repeated = store.claim("request-0001")
    assert repeated["duplicate_request"] is True
    assert repeated["message_id"] == "<abc@example.com>"


def test_idempotency_key_refuses_automatic_retry_after_uncertain_attempt(tmp_path: Path):
    store = IdempotencyStore(tmp_path / "state.sqlite3")
    assert store.claim("request-0002") is None
    store.mark_uncertain("request-0002", "SMTP connection dropped after DATA")

    with pytest.raises(RuntimeError, match="not safe to retry"):
        store.claim("request-0002")


def test_idempotency_key_requires_reasonable_length(tmp_path: Path):
    store = IdempotencyStore(tmp_path / "state.sqlite3")
    with pytest.raises(ValueError):
        store.claim("short")
