"""Email parsing, MIME composition and input validation helpers."""

from __future__ import annotations

import base64
import binascii
import re
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, getaddresses, make_msgid, parseaddr
from pathlib import PurePath
from typing import Any


def clean_header(value: str, field_name: str) -> str:
    """Reject header injection and normalize a user-supplied header value."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")
    if "\r" in value or "\n" in value:
        raise ValueError(f"{field_name} cannot contain newline characters.")
    return value.strip()


def decode_header_value(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeDecodeError, ValueError):
        return value


def validate_email_address(value: str) -> str:
    """Validate one mailbox address and return its normalized address part."""
    cleaned = clean_header(value, "email address")
    display_name, address = parseaddr(cleaned)
    del display_name
    if (
        not address
        or address.count("@") != 1
        or any(character.isspace() for character in address)
        or address.startswith("@")
        or address.endswith("@")
        or "." not in address.rsplit("@", 1)[-1]
    ):
        raise ValueError(f"Invalid email address: {value!r}")
    return address


def normalize_addresses(values: list[str] | None, field_name: str) -> list[str]:
    if not values:
        return []
    if len(values) > 100:
        raise ValueError(f"{field_name} cannot contain more than 100 addresses.")
    return [validate_email_address(item) for item in values]


def safe_filename(value: str | None) -> str:
    """Return a basename without path traversal or control characters."""
    if not value:
        return "attachment"
    cleaned = value.replace("\\", "/")
    name = PurePath(cleaned).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    if name in {"", ".", ".."}:
        return "attachment"
    return name[:240]


def imap_quote(value: str) -> str:
    """Quote a user-supplied IMAP string, rejecting line breaks."""
    cleaned = clean_header(value, "IMAP search value")
    return '"' + cleaned.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_message(raw: bytes, *, max_body_chars: int = 40000) -> dict[str, Any]:
    """Parse RFC 5322 bytes into safe structured headers, bodies and attachment metadata."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    header_names = (
        "From",
        "To",
        "Cc",
        "Bcc",
        "Reply-To",
        "Subject",
        "Date",
        "Message-ID",
        "In-Reply-To",
        "References",
    )
    headers = {name.lower().replace("-", "_"): decode_header_value(str(message.get(name, ""))) for name in header_names}

    def addresses(header_name: str) -> list[dict[str, str]]:
        raw_value = message.get(header_name, "")
        parsed = []
        for display_name, address in getaddresses([str(raw_value)]):
            if address:
                parsed.append(
                    {
                        "name": decode_header_value(display_name),
                        "email": address,
                    }
                )
        return parsed

    headers["from"] = addresses("From")
    headers["to"] = addresses("To")
    headers["cc"] = addresses("Cc")
    headers["bcc"] = addresses("Bcc")
    headers["reply_to"] = addresses("Reply-To")

    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []
    part_index = 0

    parts = message.walk() if message.is_multipart() else [message]
    for part in parts:
        part_index += 1
        if part.is_multipart():
            continue

        disposition = part.get_content_disposition()
        filename_header = part.get_filename()
        filename = safe_filename(decode_header_value(filename_header)) if filename_header else None
        payload = part.get_payload(decode=True) or b""
        content_type = part.get_content_type()

        if disposition == "attachment" or filename:
            attachments.append(
                {
                    "part_index": part_index,
                    "filename": filename or "attachment",
                    "content_type": content_type,
                    "size_bytes": len(payload),
                    "disposition": disposition or "inline",
                    "content_id": str(part.get("Content-ID", "")).strip("<>"),
                }
            )
            continue

        if content_type in {"text/plain", "text/html"}:
            charset = part.get_content_charset() or "utf-8"
            try:
                body = payload.decode(charset, errors="replace")
            except LookupError:
                body = payload.decode("utf-8", errors="replace")
            if content_type == "text/plain":
                text_parts.append(body)
            else:
                html_parts.append(body)

    plain_text = "\n\n".join(text_parts)
    html = "\n\n".join(html_parts)
    truncated = len(plain_text) > max_body_chars or len(html) > max_body_chars

    return {
        "headers": headers,
        "text_body": plain_text[:max_body_chars],
        "html_body": html[:max_body_chars],
        "body_truncated": truncated,
        "attachments": attachments,
        "content_type": message.get_content_type(),
    }


def build_message(
    *,
    from_address: str,
    from_name: str,
    to: list[str],
    cc: list[str] | None,
    bcc: list[str] | None,
    reply_to: str | None,
    subject: str,
    text_body: str,
    html_body: str | None,
    attachments: list[dict[str, str]] | None,
    max_attachment_bytes: int,
    message_id: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
) -> EmailMessage:
    """Create a standards-compliant MIME email message."""
    from_address = validate_email_address(from_address)
    to = normalize_addresses(to, "To")
    cc = normalize_addresses(cc, "CC")
    bcc = normalize_addresses(bcc, "BCC")
    if not to and not cc and not bcc:
        raise ValueError("At least one To, CC or BCC recipient is required.")

    subject = clean_header(subject, "Subject")
    if not subject:
        raise ValueError("Subject is required.")
    text_body = text_body or ""
    if len(text_body.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Text body exceeds the 2 MiB limit.")
    if html_body and len(html_body.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("HTML body exceeds the 2 MiB limit.")

    message = EmailMessage(policy=policy.SMTP)
    message["From"] = formataddr((clean_header(from_name, "From name"), from_address))
    if to:
        message["To"] = ", ".join(to)
    if cc:
        message["Cc"] = ", ".join(cc)
    if bcc:
        message["Bcc"] = ", ".join(bcc)
    if reply_to:
        message["Reply-To"] = validate_email_address(reply_to)
    message["Subject"] = subject
    message["Message-ID"] = clean_header(message_id, "Message-ID") if message_id else make_msgid()
    if in_reply_to:
        message["In-Reply-To"] = clean_header(in_reply_to, "In-Reply-To")
    if references:
        message["References"] = clean_header(references, "References")

    message.set_content(text_body, subtype="plain", charset="utf-8")
    if html_body:
        message.add_alternative(html_body, subtype="html", charset="utf-8")

    total_attachment_bytes = 0
    if len(attachments or []) > 25:
        raise ValueError("A message cannot contain more than 25 attachments.")
    for attachment in attachments or []:
        filename = safe_filename(attachment.get("filename"))
        encoded = attachment.get("content_base64", "")
        if not encoded:
            raise ValueError(f"Attachment {filename!r} has no Base64 content.")
        remaining_bytes = max_attachment_bytes - total_attachment_bytes
        if len(encoded) > 4 * ((remaining_bytes + 2) // 3) + 4:
            raise ValueError(f"Attachment {filename!r} exceeds the configured size limit.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError(f"Attachment {filename!r} is not valid Base64.") from exc
        total_attachment_bytes += len(data)
        if total_attachment_bytes > max_attachment_bytes:
            raise ValueError(
                f"Combined attachments exceed the {max_attachment_bytes}-byte limit."
            )

        content_type = attachment.get("content_type", "application/octet-stream")
        if not re.fullmatch(r"[A-Za-z0-9!#        if "/" not in content_type or any(ch in content_type for ch in "\r\n"):^_.+-]+/[A-Za-z0-9!#        if "/" not in content_type or any(ch in content_type for ch in "\r\n"):^_.+-]+", content_type):
            raise ValueError(f"Invalid content type for attachment {filename!r}.")
        maintype, subtype = content_type.split("/", 1)
        message.add_attachment(
            data,
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )

    return message
