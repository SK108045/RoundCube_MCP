import pytest

from roundcube_mcp.config import Settings


def test_defaults_match_confirmed_mail_servers(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "mailbox@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    settings = Settings.from_env()

    assert settings.imap_host == "mail.oraforgetech.com"
    assert settings.imap_port == 993
    assert settings.imap_security == "ssl"
    assert settings.smtp_host == "mail.oraforgetech.com"
    assert settings.smtp_port == 587
    assert settings.smtp_security == "starttls"


def test_mailbox_credentials_are_required(monkeypatch):
    monkeypatch.delenv("MAIL_USERNAME", raising=False)
    monkeypatch.delenv("MAIL_PASSWORD", raising=False)
    settings = Settings.from_env()

    with pytest.raises(ValueError, match="MAIL_USERNAME"):
        settings.validate_mailbox()


def test_http_mode_requires_long_bearer_token(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "mailbox@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    monkeypatch.setenv("MCP_AUTH_TOKEN", "short")
    settings = Settings.from_env()

    with pytest.raises(ValueError, match="32 characters"):
        settings.validate_http()


def test_sender_identity_must_match_authenticated_mailbox(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "mailbox@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    monkeypatch.setenv("MAIL_FROM", "spoof@example.com")
    settings = Settings.from_env()

    with pytest.raises(ValueError, match="must match MAIL_USERNAME"):
        settings.validate_mailbox()
