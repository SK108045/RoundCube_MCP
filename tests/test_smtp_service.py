from roundcube_mcp.config import Settings
from roundcube_mcp.email_utils import build_message
from roundcube_mcp.smtp_service import SMTPService


def test_recipient_extraction_includes_bcc_envelope_without_losing_bcc_header(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    settings = Settings.from_env()
    service = SMTPService(settings=settings, imap=None, idempotency=None)

    message = build_message(
        from_address="sender@example.com",
        from_name="Oraforge",
        to=["Recipient One <one@example.com>"],
        cc=["two@example.com"],
        bcc=["hidden@example.com"],
        reply_to=None,
        subject="Test",
        text_body="Hello",
        html_body=None,
        attachments=None,
        max_attachment_bytes=1024,
    )

    assert "hidden@example.com" in message["Bcc"]
    assert service._recipient_addresses(message) == [
        "one@example.com",
        "two@example.com",
        "hidden@example.com",
    ]


def test_smtp_recipients_are_deduplicated(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "sender@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    settings = Settings.from_env()
    service = SMTPService(settings=settings, imap=None, idempotency=None)

    message = build_message(
        from_address="sender@example.com",
        from_name="Oraforge",
        to=["same@example.com"],
        cc=["same@example.com"],
        bcc=None,
        reply_to=None,
        subject="Test",
        text_body="Hello",
        html_body=None,
        attachments=None,
        max_attachment_bytes=1024,
    )

    assert service._recipient_addresses(message) == ["same@example.com"]
