"""MCP tool registry and local/remote server entry point."""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import uvicorn
from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from .config import Settings
from .imap_service import IMAPService
from .oauth import OwnerOAuthProvider, register_owner_routes
from .smtp_service import SMTPService
from .state import IdempotencyStore

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("ora-forge-roundcube-mcp")

SERVER_NAME = "Oraforge Roundcube Mail"
_TOOLS: list[Callable[..., Any]] = []
_SEND_TOOLS: list[Callable[..., Any]] = []


def tool(function: Callable[..., Any]) -> Callable[..., Any]:
    """Remember a tool function so build_server() can register it on any server."""
    _TOOLS.append(function)
    return function


def send_tool(function: Callable[..., Any]) -> Callable[..., Any]:
    """Like @tool, but only registered when MAIL_ALLOW_SEND=true.

    The `confirmed=true` flag on these tools is set by the AI itself, so it is not a
    real human approval. By default the AI can only save drafts; a person sends them.
    """
    _SEND_TOOLS.append(function)
    return function


def build_server(*, allow_send: bool | None = None, **server_kwargs: Any) -> MCPServer:
    """Create an MCPServer with every tool. Extra arguments (like OAuth) go to MCPServer."""
    if allow_send is None:
        allow_send = Settings.from_env().allow_send
    server = MCPServer(SERVER_NAME, **server_kwargs)
    for function in _TOOLS:
        server.add_tool(function)
    if allow_send:
        for function in _SEND_TOOLS:
            server.add_tool(function)
    else:
        logger.info("Sending is off (MAIL_ALLOW_SEND is not true): send tools are not exposed.")
    return server


@lru_cache(maxsize=1)
def services() -> tuple[Settings, IMAPService, SMTPService]:
    settings = Settings.from_env()
    settings.validate_mailbox()
    imap = IMAPService(settings)
    state = IdempotencyStore(settings.state_db_path)
    smtp = SMTPService(settings, imap, state)
    return settings, imap, smtp


@tool
def get_mailbox_status() -> dict[str, Any]:
    """Return mailbox identity, folders, message counts and unread counts."""
    _, imap, _ = services()
    return imap.get_mailbox_status()


@tool
def list_folders() -> list[dict[str, Any]]:
    """List IMAP folders with special-use flags and hierarchy delimiter."""
    _, imap, _ = services()
    return imap.list_folders()


@tool
def get_folder_details(folder: str) -> dict[str, Any]:
    """Get the flags, total message count and unread count for one folder."""
    _, imap, _ = services()
    return imap.get_folder_details(folder)


@tool
def create_folder(folder: str) -> dict[str, Any]:
    """Create a mailbox folder."""
    _, imap, _ = services()
    return imap.create_folder(folder)


@tool
def rename_folder(old_folder: str, new_folder: str) -> dict[str, Any]:
    """Rename a folder. INBOX cannot be renamed."""
    _, imap, _ = services()
    return imap.rename_folder(old_folder, new_folder)


@tool
def delete_folder(folder: str, confirmed: bool = False) -> dict[str, Any]:
    """Delete a folder. Requires confirmed=true and protects system folders."""
    _, imap, _ = services()
    return imap.delete_folder(folder, confirmed=confirmed)


@tool
def subscribe_folder(folder: str, subscribe: bool = True) -> dict[str, Any]:
    """Subscribe or unsubscribe the mailbox from a folder."""
    _, imap, _ = services()
    return imap.subscribe_folder(folder, subscribe=subscribe)


@tool
def search_emails(
    folder: str = "INBOX",
    sender: str = "",
    recipient: str = "",
    subject: str = "",
    query: str = "",
    since: str = "",
    before: str = "",
    unread_only: bool = False,
    read_only: bool = False,
    flagged_only: bool = False,
    message_id: str = "",
    has_attachments: bool | None = None,
    limit: int = 25,
    scan_limit: int = 500,
) -> dict[str, Any]:
    """Search by sender, recipient, subject, text, dates, flags, Message-ID or attachment presence.

    Dates must be YYYY-MM-DD. Search results return IMAP UIDs, not unstable sequence numbers.
    Attachment-presence searches inspect at most scan_limit recent candidate messages.
    """
    _, imap, _ = services()
    return imap.search_emails(
        folder=folder,
        sender=sender,
        recipient=recipient,
        subject=subject,
        query=query,
        since=since,
        before=before,
        unread_only=unread_only,
        read_only=read_only,
        flagged_only=flagged_only,
        message_id=message_id,
        has_attachments=has_attachments,
        limit=limit,
        scan_limit=scan_limit,
    )


@tool
def read_email(folder: str, uid: str, mark_as_read: bool = False) -> dict[str, Any]:
    """Read a message's headers, text/HTML bodies and attachment metadata.

    The message remains unread unless mark_as_read=true.
    """
    _, imap, _ = services()
    return imap.read_email(folder, uid, mark_as_read=mark_as_read)


@tool
def read_email_headers(folder: str, uid: str) -> dict[str, Any]:
    """Retrieve message headers without the body; use list_attachments for MIME metadata."""
    _, imap, _ = services()
    return imap.read_email_headers(folder, uid)


@tool
def get_email_thread(folder: str, uid: str, max_messages: int = 30) -> dict[str, Any]:
    """Find related messages across folders using Message-ID, In-Reply-To and References."""
    _, imap, _ = services()
    return imap.get_email_thread(folder, uid, max_messages=max_messages)


@tool
def get_thread_messages(folder: str, uid: str, max_messages: int = 30) -> dict[str, Any]:
    """Return the messages associated with an email conversation."""
    _, imap, _ = services()
    return imap.get_email_thread(folder, uid, max_messages=max_messages)


@tool
def mark_as_read(folder: str, uid: str) -> dict[str, Any]:
    """Mark one message as read."""
    _, imap, _ = services()
    return imap.mark_as_read(folder, uid)


@tool
def mark_as_unread(folder: str, uid: str) -> dict[str, Any]:
    """Mark one message as unread."""
    _, imap, _ = services()
    return imap.mark_as_unread(folder, uid)


@tool
def star_email(folder: str, uid: str) -> dict[str, Any]:
    """Flag a message as starred."""
    _, imap, _ = services()
    return imap.star_email(folder, uid)


@tool
def unstar_email(folder: str, uid: str) -> dict[str, Any]:
    """Remove the starred flag from a message."""
    _, imap, _ = services()
    return imap.unstar_email(folder, uid)


@tool
def archive_email(folder: str, uid: str) -> dict[str, Any]:
    """Move a message into the configured Archive folder, creating it if absent."""
    _, imap, _ = services()
    return imap.archive_email(folder, uid)


@tool
def move_email(folder: str, uid: str, destination: str) -> dict[str, Any]:
    """Move a message. Uses UID MOVE or a UIDPLUS-safe copy/expunge fallback."""
    _, imap, _ = services()
    return imap.move_email(folder, uid, destination)


@tool
def copy_email(folder: str, uid: str, destination: str) -> dict[str, Any]:
    """Copy a message into another folder."""
    _, imap, _ = services()
    return imap.copy_email(folder, uid, destination)


@tool
def trash_email(folder: str, uid: str) -> dict[str, Any]:
    """Move a message into the configured Trash folder; does not permanently delete it."""
    _, imap, _ = services()
    return imap.trash_email(folder, uid)


@tool
def restore_email(uid: str, destination: str = "INBOX") -> dict[str, Any]:
    """Restore a message from Trash to the selected destination folder."""
    _, imap, _ = services()
    return imap.restore_email(uid, destination)


@tool
def delete_email(folder: str, uid: str, confirmed: bool = False) -> dict[str, Any]:
    """Permanently delete a message only when explicitly enabled and confirmed.

    MAIL_ALLOW_PERMANENT_DELETE defaults to false. The server also requires UIDPLUS.
    """
    _, imap, _ = services()
    return imap.delete_email(folder, uid, confirmed=confirmed)


@tool
def list_attachments(folder: str, uid: str) -> dict[str, Any]:
    """List attachment names, MIME types, sizes and MIME part indexes."""
    _, imap, _ = services()
    return imap.list_attachments(folder, uid)


@tool
def get_attachment_details(folder: str, uid: str, part_index: int) -> dict[str, Any]:
    """Get metadata for one attachment using its MIME part index."""
    _, imap, _ = services()
    return imap.get_attachment_details(folder, uid, part_index)


@tool
def download_attachment(folder: str, uid: str, part_index: int) -> dict[str, Any]:
    """Download an attachment as Base64, subject to configured size limits."""
    _, imap, _ = services()
    return imap.download_attachment(folder, uid, part_index)


@send_tool
def send_email(
    to: list[str],
    subject: str,
    text_body: str,
    idempotency_key: str,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    reply_to: str | None = None,
    html_body: str | None = None,
    attachments: list[dict[str, str]] | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Send an email with optional CC, BCC, Reply-To, HTML and Base64 attachments.

    Requires confirmed=true after the user explicitly authorizes this send. Provide a
    unique idempotency_key (at least 8 characters). Reusing a completed key returns its
    previous result; uncertain attempts are not automatically resent.
    """
    if not confirmed:
        raise PermissionError("Sending is disabled until the user explicitly confirms this email.")
    _, _, smtp = services()
    return smtp.send_email(
        to=to,
        subject=subject,
        text_body=text_body,
        idempotency_key=idempotency_key,
        cc=cc,
        bcc=bcc,
        reply_to=reply_to,
        html_body=html_body,
        attachments=attachments,
    )


@send_tool
def reply_email(
    folder: str,
    uid: str,
    text_body: str,
    idempotency_key: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Reply to a message. Requires confirmed=true after explicit user authorization."""
    if not confirmed:
        raise PermissionError("Sending a reply requires explicit user confirmation.")
    _, _, smtp = services()
    return smtp.reply_email(folder, uid, text_body, idempotency_key, reply_all=False)


@send_tool
def reply_all(
    folder: str,
    uid: str,
    text_body: str,
    idempotency_key: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Reply-all to a message. Requires confirmed=true after explicit user authorization."""
    if not confirmed:
        raise PermissionError("Sending a reply-all requires explicit user confirmation.")
    _, _, smtp = services()
    return smtp.reply_email(folder, uid, text_body, idempotency_key, reply_all=True)


@send_tool
def forward_email(
    folder: str,
    uid: str,
    to: list[str],
    text_body: str,
    idempotency_key: str,
    cc: list[str] | None = None,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Forward a message. Requires confirmed=true; original attachments are not reattached."""
    if not confirmed:
        raise PermissionError("Forwarding requires explicit user confirmation.")
    _, _, smtp = services()
    return smtp.forward_email(folder, uid, to, text_body, idempotency_key, cc=cc)


@tool
def create_draft(
    to: list[str],
    subject: str,
    text_body: str,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    reply_to: str | None = None,
    html_body: str | None = None,
    attachments: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Save a new draft into the configured IMAP Drafts folder."""
    _, _, smtp = services()
    return smtp.create_draft(
        to=to, subject=subject, text_body=text_body, cc=cc, bcc=bcc,
        reply_to=reply_to, html_body=html_body, attachments=attachments,
    )


@tool
def list_drafts(limit: int = 25) -> dict[str, Any]:
    """List message summaries in the configured Drafts folder."""
    _, _, smtp = services()
    return smtp.list_drafts(limit=limit)


@tool
def read_draft(uid: str) -> dict[str, Any]:
    """Read one draft from the configured Drafts folder."""
    _, _, smtp = services()
    return smtp.read_draft(uid)


@tool
def update_draft(
    uid: str,
    to: list[str],
    subject: str,
    text_body: str,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    html_body: str | None = None,
) -> dict[str, Any]:
    """Save a replacement draft, then attempt to move the old draft to Trash."""
    _, _, smtp = services()
    return smtp.update_draft(
        uid, to=to, subject=subject, text_body=text_body,
        cc=cc, bcc=bcc, html_body=html_body,
    )


@tool
def delete_draft(uid: str) -> dict[str, Any]:
    """Move a draft to Trash rather than permanently deleting it."""
    _, _, smtp = services()
    return smtp.delete_draft(uid)


@tool
def bulk_mark_read(folder: str, uids: list[str]) -> dict[str, Any]:
    """Mark up to 100 messages as read and report per-message outcomes."""
    _, imap, _ = services()
    return imap.bulk_mark(folder, uids, read=True)


@tool
def bulk_mark_unread(folder: str, uids: list[str]) -> dict[str, Any]:
    """Mark up to 100 messages as unread and report per-message outcomes."""
    _, imap, _ = services()
    return imap.bulk_mark(folder, uids, read=False)


@tool
def bulk_move_emails(
    folder: str, uids: list[str], destination: str, confirmed: bool = False
) -> dict[str, Any]:
    """Move up to 100 messages. Requires explicit confirmed=true."""
    if not confirmed:
        raise PermissionError("Bulk moving messages requires explicit user confirmation.")
    _, imap, _ = services()
    return imap.bulk_move(folder, uids, destination)


@tool
def bulk_trash_emails(folder: str, uids: list[str], confirmed: bool = False) -> dict[str, Any]:
    """Move up to 100 messages into Trash. Requires explicit confirmed=true."""
    if not confirmed:
        raise PermissionError("Bulk trashing messages requires explicit user confirmation.")
    _, imap, _ = services()
    return imap.bulk_trash(folder, uids)


# Default server: used for stdio, bearer-token mode and `mcp dev`.
mcp = build_server()


class BearerAuthMiddleware:
    """Protect all remote MCP HTTP routes with a static bearer token.

    This is API-key style authentication, not an OAuth authorization server.
    Keep HTTP mode behind HTTPS and rotate MCP_AUTH_TOKEN periodically.
    """

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        if path == "/health" and method == "GET":
            body = json.dumps({"status": "ok", "service": "ora-forge-roundcube-mcp"}).encode()
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())],
            })
            await send({"type": "http.response.body", "body": body})
            return

        headers = dict(scope.get("headers", []))
        supplied = headers.get(b"authorization", b"")
        if not hmac.compare_digest(supplied, self.expected):
            body = b'{"error":"unauthorized","message":"A valid Bearer token is required."}'
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b'Bearer realm="Oraforge Roundcube MCP"'),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)


class RegistrationHelpMiddleware:
    """Show browser-friendly guidance for GET /register; OAuth registration stays POST."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (
            scope.get("type") == "http"
            and scope.get("method") == "GET"
            and scope.get("path") == "/register"
        ):
            response = JSONResponse(
                {
                    "endpoint": "/register",
                    "method": "POST",
                    "content_type": "application/json",
                    "description": "OAuth 2.0 Dynamic Client Registration (RFC 7591).",
                    "required_fields": ["client_name", "redirect_uris"],
                    "note": (
                        "Opening this URL in a browser sends GET. OAuth clients register "
                        "by POSTing JSON here."
                    ),
                },
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def build_oauth_app(settings: Settings, security: TransportSecuritySettings) -> Any:
    """Streamable HTTP app protected by OAuth (the login ChatGPT can use)."""
    resource_url = f"{settings.public_url}/mcp"
    provider = OwnerOAuthProvider(
        db_path=settings.oauth_db_path,
        public_url=settings.public_url,
        resource_url=resource_url,
        owner_password=settings.oauth_owner_password,
        allowed_redirect_hosts=settings.oauth_allowed_redirect_hosts,
        access_token_ttl=settings.oauth_access_token_ttl,
        refresh_token_ttl=settings.oauth_refresh_token_ttl,
    )
    server = build_server(
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=settings.public_url,
            resource_server_url=resource_url,
            validate_token_resource=True,
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        ),
    )
    register_owner_routes(server, provider)
    app = server.streamable_http_app(transport_security=security)
    return RegistrationHelpMiddleware(app)


def main() -> None:
    parser = argparse.ArgumentParser(description="Oraforge Roundcube MCP server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default=None,
        help="Override MCP_TRANSPORT",
    )
    args = parser.parse_args()

    settings = Settings.from_env()
    settings.validate_mailbox()
    transport = args.transport or settings.mcp_transport

    if transport == "stdio":
        logger.info("Starting local MCP server over stdio")
        mcp.run(transport="stdio")
        return

    if transport != "streamable-http":
        raise SystemExit("MCP_TRANSPORT must be 'stdio' or 'streamable-http'.")

    settings.validate_http()
    security = TransportSecuritySettings(
        allowed_hosts=list(settings.allowed_hosts),
        allowed_origins=list(settings.allowed_origins),
    )
    if settings.mcp_auth_mode == "oauth":
        app = build_oauth_app(settings, security)
    else:
        app = mcp.streamable_http_app(transport_security=security)
        app = BearerAuthMiddleware(app, settings.mcp_auth_token)
    logger.info(
        "Starting Streamable HTTP MCP server on %s:%s", settings.mcp_host, settings.mcp_port
    )
    uvicorn.run(app, host=settings.mcp_host, port=settings.mcp_port, log_level="info")


if __name__ == "__main__":
    main()
