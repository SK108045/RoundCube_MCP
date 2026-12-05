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


def test_oauth_mode_needs_https_url_and_long_passphrase(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "mailbox@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    monkeypatch.setenv("MCP_AUTH_MODE", "oauth")
    monkeypatch.setenv("MCP_PUBLIC_URL", "http://mail-mcp.example.com")
    monkeypatch.setenv("OAUTH_OWNER_PASSWORD", "x" * 20)
    with pytest.raises(ValueError, match="MCP_PUBLIC_URL"):
        Settings.from_env().validate_http()

    monkeypatch.setenv("MCP_PUBLIC_URL", "https://mail-mcp.example.com/")
    monkeypatch.setenv("OAUTH_OWNER_PASSWORD", "short")
    with pytest.raises(ValueError, match="16 characters"):
        Settings.from_env().validate_http()

    monkeypatch.setenv("OAUTH_OWNER_PASSWORD", "a-long-enough-passphrase")
    settings = Settings.from_env()
    settings.validate_http()
    assert settings.public_url == "https://mail-mcp.example.com"


def test_default_oauth_redirect_hosts_include_chatgpt_claude_and_gemini(monkeypatch):
    monkeypatch.delenv("OAUTH_ALLOWED_REDIRECT_HOSTS", raising=False)
    settings = Settings.from_env()
    hosts = set(settings.oauth_allowed_redirect_hosts)

    assert "chatgpt.com" in hosts
    assert "chat.openai.com" in hosts
    assert "claude.ai" in hosts
    assert "oauth-redirect.googleusercontent.com" in hosts
    assert "oauth-redirect-sandbox.googleusercontent.com" in hosts
    assert "oauth-redirect-test.googleusercontent.com" in hosts


def test_unknown_auth_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("MAIL_USERNAME", "mailbox@example.com")
    monkeypatch.setenv("MAIL_PASSWORD", "local-test-password")
    monkeypatch.setenv("MCP_AUTH_MODE", "magic")
    with pytest.raises(ValueError, match="MCP_AUTH_MODE"):
        Settings.from_env().validate_http()
