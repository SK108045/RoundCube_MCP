"""Environment-backed configuration for the Roundcube MCP server."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Settings:
    mail_username: str
    mail_password: str
    mail_from: str
    mail_from_name: str

    imap_host: str
    imap_port: int
    imap_security: str
    imap_timeout: int

    smtp_host: str
    smtp_port: int
    smtp_security: str
    smtp_timeout: int

    sent_folder: str
    drafts_folder: str
    trash_folder: str
    junk_folder: str
    archive_folder: str
    save_sent_copy: bool

    max_attachment_bytes: int
    max_message_bytes: int
    allow_permanent_delete: bool
    default_search_limit: int

    mcp_transport: str
    mcp_host: str
    mcp_port: int
    mcp_auth_token: str
    allowed_hosts: tuple[str, ...]
    allowed_origins: tuple[str, ...]

    state_db_path: Path

    # Remote login mode. "bearer" = one fixed token (old behaviour).
    # "oauth" = OAuth 2.1 login page, which is what ChatGPT needs.
    allow_send: bool = False
    mcp_auth_mode: str = "bearer"
    public_url: str = ""
    oauth_owner_password: str = ""
    oauth_allowed_redirect_hosts: tuple[str, ...] = ()
    oauth_db_path: Path = Path("./data/oauth.sqlite3")
    oauth_access_token_ttl: int = 3600
    oauth_refresh_token_ttl: int = 30 * 24 * 3600

    @classmethod
    def from_env(cls) -> Settings:
        username = os.getenv("MAIL_USERNAME", "").strip()
        return cls(
            mail_username=username,
            mail_password=os.getenv("MAIL_PASSWORD", ""),
            mail_from=os.getenv("MAIL_FROM", "").strip() or username,
            mail_from_name=os.getenv("MAIL_FROM_NAME", "Oraforge Partnerships").strip(),
            imap_host=os.getenv("IMAP_HOST", "mail.oraforgetech.com").strip(),
            imap_port=_int_env("IMAP_PORT", 993),
            imap_security=os.getenv("IMAP_SECURITY", "ssl").strip().lower(),
            imap_timeout=_int_env("IMAP_TIMEOUT", 30),
            smtp_host=os.getenv("SMTP_HOST", "mail.oraforgetech.com").strip(),
            smtp_port=_int_env("SMTP_PORT", 587),
            smtp_security=os.getenv("SMTP_SECURITY", "starttls").strip().lower(),
            smtp_timeout=_int_env("SMTP_TIMEOUT", 30),
            sent_folder=os.getenv("MAIL_SENT_FOLDER", "Sent").strip(),
            drafts_folder=os.getenv("MAIL_DRAFTS_FOLDER", "Drafts").strip(),
            trash_folder=os.getenv("MAIL_TRASH_FOLDER", "Trash").strip(),
            junk_folder=os.getenv("MAIL_JUNK_FOLDER", "Junk").strip(),
            archive_folder=os.getenv("MAIL_ARCHIVE_FOLDER", "Archive").strip(),
            save_sent_copy=_bool_env("MAIL_SAVE_SENT_COPY", True),
            max_attachment_bytes=_int_env("MAIL_MAX_ATTACHMENT_BYTES", 10 * 1024 * 1024),
            max_message_bytes=_int_env("MAIL_MAX_MESSAGE_BYTES", 20 * 1024 * 1024),
            allow_permanent_delete=_bool_env("MAIL_ALLOW_PERMANENT_DELETE", False),
            default_search_limit=_int_env("MAIL_DEFAULT_SEARCH_LIMIT", 25),
            mcp_transport=os.getenv("MCP_TRANSPORT", "stdio").strip().lower(),
            mcp_host=os.getenv("MCP_HOST", "127.0.0.1").strip(),
            mcp_port=_int_env("MCP_PORT", 8000),
            mcp_auth_token=os.getenv("MCP_AUTH_TOKEN", ""),
            allowed_hosts=tuple(
                item.strip()
                for item in os.getenv(
                    "MCP_ALLOWED_HOSTS", "localhost,localhost:*,127.0.0.1,127.0.0.1:*"
                ).split(",")
                if item.strip()
            ),
            allowed_origins=tuple(
                item.strip()
                for item in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",")
                if item.strip()
            ),
            state_db_path=Path(
                os.getenv("STATE_DB_PATH", "./data/roundcube_mcp.sqlite3")
            ).expanduser(),
            allow_send=_bool_env("MAIL_ALLOW_SEND", False),
            mcp_auth_mode=os.getenv("MCP_AUTH_MODE", "bearer").strip().lower(),
            public_url=os.getenv("MCP_PUBLIC_URL", "").strip().rstrip("/"),
            oauth_owner_password=os.getenv("OAUTH_OWNER_PASSWORD", ""),
            oauth_allowed_redirect_hosts=tuple(
                item.strip().lower()
                for item in os.getenv(
                    "OAUTH_ALLOWED_REDIRECT_HOSTS",
                    "chatgpt.com,chat.openai.com,platform.openai.com,claude.ai,claude.com,"
                    "anthropic.com,console.anthropic.com,localhost,127.0.0.1,"
                    "oauth-redirect.googleusercontent.com,"
                    "oauth-redirect-sandbox.googleusercontent.com,"
                    "oauth-redirect-test.googleusercontent.com",
                ).split(",")
                if item.strip()
            ),
            oauth_db_path=Path(
                os.getenv("OAUTH_DB_PATH", "./data/oauth.sqlite3")
            ).expanduser(),
            oauth_access_token_ttl=_int_env("OAUTH_ACCESS_TOKEN_TTL", 3600, minimum=60),
            oauth_refresh_token_ttl=_int_env(
                "OAUTH_REFRESH_TOKEN_TTL", 30 * 24 * 3600, minimum=3600
            ),
        )

    def validate_mailbox(self) -> None:
        if not self.mail_username:
            raise ValueError("MAIL_USERNAME is required. Set the exact mailbox address in .env.")
        if not self.mail_password:
            raise ValueError(
                "MAIL_PASSWORD is required. Set it in .env or the deployment secret store."
            )
        if self.imap_security not in {"ssl", "starttls"}:
            raise ValueError("IMAP_SECURITY must be 'ssl' or 'starttls'.")
        if self.smtp_security not in {"ssl", "starttls"}:
            raise ValueError("SMTP_SECURITY must be 'ssl' or 'starttls'.")
        if not self.imap_host or not self.smtp_host:
            raise ValueError("IMAP_HOST and SMTP_HOST are required.")
        if not self.mail_from:
            raise ValueError("MAIL_FROM could not be resolved from MAIL_USERNAME.")
        if self.mail_from.lower() != self.mail_username.lower():
            raise ValueError(
                "MAIL_FROM must match MAIL_USERNAME in this version; arbitrary sender "
                "identities are not allowed."
            )

    def validate_http(self) -> None:
        self.validate_mailbox()
        if self.mcp_auth_mode not in {"bearer", "oauth"}:
            raise ValueError("MCP_AUTH_MODE must be 'bearer' or 'oauth'.")
        if self.mcp_auth_mode == "bearer" and len(self.mcp_auth_token) < 32:
            raise ValueError(
                "MCP_AUTH_TOKEN must contain at least 32 characters for streamable-http mode."
            )
        if self.mcp_auth_mode == "oauth":
            if not self.public_url.startswith("https://"):
                raise ValueError(
                    "MCP_PUBLIC_URL must be the public https:// address of this server "
                    "(for example https://mail-mcp.example.com) when MCP_AUTH_MODE=oauth."
                )
            if len(self.oauth_owner_password) < 16:
                raise ValueError(
                    "OAUTH_OWNER_PASSWORD must contain at least 16 characters "
                    "when MCP_AUTH_MODE=oauth."
                )
        if not self.allowed_hosts:
            raise ValueError("Set MCP_ALLOWED_HOSTS to the hostnames that serve this MCP endpoint.")
