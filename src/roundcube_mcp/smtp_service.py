"""SMTP sending and IMAP Drafts/Sent synchronization."""

from __future__ import annotations

import imaplib
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Any

from .config import Settings
from .email_utils import build_message
from .imap_service import IMAPService
from .state import IdempotencyStore


class SMTPService:
    def __init__(
        self,
        settings: Settings,
        imap: IMAPService,
        idempotency: IdempotencyStore,
    ) -> None:
        self.settings = settings
        self.imap = imap
        self.idempotency = idempotency

    def _build(
        self,
        *,
        to: list[str],
        subject: str,
        text_body: str,
        html_body: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        reply_to: str | None = None,
        attachments: list[dict[str, str]] | None = None,
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> EmailMessage:
        return build_message(
            from_address=self.settings.mail_from,
            from_name=self.settings.mail_from_name,
            to=to,
            cc=cc,
            bcc=bcc,
            reply_to=reply_to,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            attachments=attachments,
            max_attachment_bytes=self.settings.max_attachment_bytes,
            in_reply_to=in_reply_to,
            references=references,
        )

    def _append_sent_copy(self, message: EmailMessage) -> None:
        sent_folder = self.imap.find_special_folder(r"\Sent", self.settings.sent_folder)
        with self.imap.connection() as client:
            status, data = client.append(
                sent_folder,
                r"(\Seen)",
                imaplib.Time2Internaldate(time.time()),
                message.as_bytes(),
            )
            self.imap._check(status, data, "APPEND Sent copy")

    @staticmethod
    def _recipient_addresses(message: EmailMessage) -> list[str]:
        """Extract envelope recipients from To, Cc and Bcc headers."""
        values = []
        for header in ("To", "Cc", "Bcc"):
            values.extend(message.get_all(header, []))
        recipients = [address for _, address in getaddresses(values) if address]
        return list(dict.fromkeys(recipients))

    def _send(
        self,
        message: EmailMessage,
        recipients: list[str],
        idempotency_key: str,
    ) -> dict[str, Any]:
        previous = self.idempotency.claim(idempotency_key)
        if previous is not None:
            return previous

        try:
            if self.settings.smtp_security == "ssl":
                smtp_context = smtplib.SMTP_SSL(
                    self.settings.smtp_host,
                    self.settings.smtp_port,
                    timeout=self.settings.smtp_timeout,
                    context=ssl.create_default_context(),
                )
            else:
                smtp_context = smtplib.SMTP(
                    self.settings.smtp_host,
                    self.settings.smtp_port,
                    timeout=self.settings.smtp_timeout,
                )

            with smtp_context as smtp:
                smtp.ehlo()
                if self.settings.smtp_security == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                smtp.login(self.settings.mail_username, self.settings.mail_password)
                refused = smtp.send_message(
                    message,
                    from_addr=self.settings.mail_from,
                    to_addrs=recipients,
                )

            refused = refused or {}
            refused_serializable = {
                address: {
                    "code": response[0],
                    "response": response[1].decode("utf-8", "replace")
                    if isinstance(response[1], bytes) else str(response[1]),
                }
                for address, response in refused.items()
            }
            accepted = [address for address in recipients if address not in refused]
            if not accepted:
                raise RuntimeError(f"SMTP rejected every recipient: {refused}")

            result: dict[str, Any] = {
                "success": True,
                "status": "accepted_by_smtp",
                "message_id": str(message["Message-ID"]),
                "accepted_recipients": accepted,
                "refused_recipients": refused_serializable,
                "sent_copy_saved": False,
                "delivery_confirmed": False,
            }
            if self.settings.save_sent_copy:
                try:
                    self._append_sent_copy(message)
                    result["sent_copy_saved"] = True
                except Exception as exc:
                    result["sent_copy_warning"] = (
                        "SMTP accepted the message, but saving a copy in the IMAP Sent "
                        f"folder failed: {exc}"
                    )

            self.idempotency.mark_accepted(idempotency_key, result)
            return result
        except Exception as exc:
            self.idempotency.mark_uncertain(idempotency_key, str(exc))
            raise

    def send_email(
        self,
        *,
        to: list[str],
        subject: str,
        text_body: str,
        idempotency_key: str,
        html_body: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        reply_to: str | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        message = self._build(
            to=to,
            cc=cc,
            bcc=bcc,
            reply_to=reply_to,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
            attachments=attachments,
        )
        recipients = self._recipient_addresses(message)
        return self._send(message, recipients, idempotency_key)

    def reply_email(
        self,
        folder: str,
        uid: str,
        text_body: str,
        idempotency_key: str,
        reply_all: bool = False,
    ) -> dict[str, Any]:
        original = self.imap.read_email(folder, uid)
        headers = original["headers"]
        reply_target = headers.get("reply_to") or headers.get("from") or []
        to = [item["email"] for item in reply_target if item.get("email")]
        cc: list[str] = []

        own_address = self.settings.mail_username.lower()
        if reply_all:
            original_recipients = headers.get("to", []) + headers.get("cc", [])
            seen = {address.lower() for address in to}
            for item in original_recipients:
                address = item.get("email", "")
                if address and address.lower() != own_address and address.lower() not in seen:
                    cc.append(address)
                    seen.add(address.lower())

        if not to:
            raise ValueError("The original message has no usable Reply-To or From address.")
        original_subject = headers.get("subject", "").strip()
        subject = (
            original_subject
            if original_subject.lower().startswith("re:")
            else f"Re: {original_subject}"
        )
        original_message_id = headers.get("message_id", "").strip()
        old_references = headers.get("references", "").strip()
        references = " ".join(value for value in (old_references, original_message_id) if value)
        quoted_body = original.get("text_body", "")
        body = text_body.rstrip() + "\n\n" + (
            "On the original message:\n"
            + "\n".join("> " + line for line in quoted_body.splitlines())
        )
        message = self._build(
            to=to,
            cc=cc,
            subject=subject,
            text_body=body,
            in_reply_to=original_message_id or None,
            references=references or None,
        )
        recipients = list(dict.fromkeys(to + cc))
        return self._send(message, recipients, idempotency_key)

    def forward_email(
        self,
        folder: str,
        uid: str,
        to: list[str],
        text_body: str,
        idempotency_key: str,
        cc: list[str] | None = None,
    ) -> dict[str, Any]:
        original = self.imap.read_email(folder, uid)
        headers = original["headers"]
        subject = headers.get("subject", "")
        if not subject.lower().startswith("fwd:"):
            subject = f"Fwd: {subject}"
        forwarded = (
            f"{text_body.rstrip()}\n\n"
            "---------- Forwarded message ----------\n"
            f"From: {headers.get('from', [])}\n"
            f"Date: {headers.get('date', '')}\n"
            f"Subject: {headers.get('subject', '')}\n\n"
            f"{original.get('text_body', '')}"
        )
        message = self._build(to=to, cc=cc, subject=subject, text_body=forwarded)
        recipients = self._recipient_addresses(message)
        return self._send(message, recipients, idempotency_key)

    def create_draft(
        self,
        *,
        to: list[str],
        subject: str,
        text_body: str,
        html_body: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        reply_to: str | None = None,
        attachments: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        message = self._build(
            to=to, cc=cc, bcc=bcc, reply_to=reply_to, subject=subject,
            text_body=text_body, html_body=html_body, attachments=attachments,
        )
        drafts_folder = self.imap.find_special_folder(r"\Drafts", self.settings.drafts_folder)
        with self.imap.connection() as client:
            status, data = client.append(
                drafts_folder,
                r"(\Draft)",
                imaplib.Time2Internaldate(time.time()),
                message.as_bytes(),
            )
            self.imap._check(status, data, "APPEND Draft")
        return {
            "success": True,
            "folder": drafts_folder,
            "message_id": str(message["Message-ID"]),
            "note": "Draft saved to the configured IMAP Drafts folder.",
        }

    def list_drafts(self, limit: int = 25) -> dict[str, Any]:
        folder = self.imap.find_special_folder(r"\\Drafts", self.settings.drafts_folder)
        return self.imap.search_emails(folder=folder, limit=limit)

    def read_draft(self, uid: str) -> dict[str, Any]:
        folder = self.imap.find_special_folder(r"\\Drafts", self.settings.drafts_folder)
        return self.imap.read_email(folder, uid)

    def update_draft(
        self,
        uid: str,
        *,
        to: list[str],
        subject: str,
        text_body: str,
        html_body: str | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
    ) -> dict[str, Any]:
        # Save the replacement first; only then move the old draft to Trash.
        replacement = self.create_draft(
            to=to, cc=cc, bcc=bcc, subject=subject, text_body=text_body, html_body=html_body
        )
        try:
            drafts_folder = self.imap.find_special_folder(r"\\Drafts", self.settings.drafts_folder)
            self.imap.move_email(drafts_folder, uid, self.settings.trash_folder)
            replacement["old_draft_moved_to_trash"] = True
        except Exception as exc:
            replacement["old_draft_moved_to_trash"] = False
            replacement["warning"] = (
                "Replacement draft was saved, but the previous draft could not be moved: "
                f"{exc}"
            )
        return replacement

    def delete_draft(self, uid: str) -> dict[str, Any]:
        drafts_folder = self.imap.find_special_folder(r"\\Drafts", self.settings.drafts_folder)
        return self.imap.move_email(drafts_folder, uid, self.settings.trash_folder)
