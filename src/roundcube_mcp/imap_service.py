"""IMAP mailbox operations using stable UID-based message identifiers."""
from __future__ import annotations

import base64
import imaplib
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from email import policy
from email.parser import BytesParser
from typing import Any

from .config import Settings
from .email_utils import imap_quote, parse_message, safe_filename


class IMAPService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @contextmanager
    def connection(self) -> Iterator[imaplib.IMAP4]:
        self.settings.validate_mailbox()
        client = None
        try:
            if self.settings.imap_security == "ssl":
                client = imaplib.IMAP4_SSL(
                    self.settings.imap_host,
                    self.settings.imap_port,
                    ssl_context=ssl.create_default_context(),
                    timeout=self.settings.imap_timeout,
                )
            else:
                client = imaplib.IMAP4(
                    self.settings.imap_host,
                    self.settings.imap_port,
                    timeout=self.settings.imap_timeout,
                )
                client.starttls(ssl_context=ssl.create_default_context())
            status, data = client.login(self.settings.mail_username, self.settings.mail_password)
            self._check(status, data, "LOGIN")
            yield client
        finally:
            if client is not None:
                try:
                    client.logout()
                except Exception:
                    pass

    @staticmethod
    def _check(status: str, data: Any, operation: str) -> Any:
        if status != "OK":
            detail = str(data)[:500]
            raise RuntimeError(f"IMAP {operation} failed: {detail}")
        return data

    @staticmethod
    def _uid(uid: str) -> str:
        value = str(uid).strip()
        if not value.isdigit() or int(value) <= 0:
            raise ValueError("Use a positive IMAP UID, not a message sequence number.")
        return value

    @staticmethod
    def _folder(folder: str) -> str:
        value = str(folder).strip()
        if not value or "\r" in value or "\n" in value:
            raise ValueError("A valid folder name is required.")
        return value

    def _select(self, client: imaplib.IMAP4, folder: str, readonly: bool = True) -> int:
        folder = self._folder(folder)
        status, data = client.select(folder, readonly=readonly)
        self._check(status, data, "SELECT")
        try:
            return int(data[0])
        except (IndexError, TypeError, ValueError):
            return 0

    @staticmethod
    def _imap_text(value: Any) -> str:
        """Normalize imaplib protocol values across Python versions/providers."""
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value or "")

    @classmethod
    def _decode_folder(cls, raw: bytes | str) -> dict[str, Any]:
        text = cls._imap_text(raw).strip()
        match = re.match(r'^\(([^)]*)\)\s+(NIL|"[^"]*")\s+(.+)
        if not match:
            return {"name": text, "flags": [], "delimiter": None, "raw": text}
        delimiter = match.group(2)
        name = match.group(3).strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        return {
            "name": name,
            "flags": match.group(1).split(),
            "delimiter": None if delimiter == "NIL" else delimiter[1:-1],
            "raw": text,
        }

    def _list_folders(self, client: imaplib.IMAP4) -> list[dict[str, Any]]:
        status, data = client.list()
        self._check(status, data, "LIST")
        return [self._decode_folder(item) for item in data or [] if isinstance(item, (bytes, str))]

    def list_folders(self) -> list[dict[str, Any]]:
        with self.connection() as client:
            return self._list_folders(client)

    def _find_special(self, client: imaplib.IMAP4, flag: str, fallback: str) -> str:
        for folder in self._list_folders(client):
            if flag.lower() in [item.lower() for item in folder["flags"]]:
                return folder["name"]
        return fallback

    def find_special_folder(self, flag: str, fallback: str) -> str:
        """Resolve an IMAP special-use folder, falling back to configured name."""
        with self.connection() as client:
            return self._find_special(client, flag, fallback)

    def get_mailbox_status(self) -> dict[str, Any]:
        with self.connection() as client:
            folders = self._list_folders(client)
            stats = []
            for folder in folders:
                try:
                    total = self._select(client, folder["name"])
                    status, data = client.uid("SEARCH", None, "UNSEEN")
                    self._check(status, data, "SEARCH UNSEEN")
                    unread = len((data[0] or b"").split()) if data else 0
                    stats.append({"name": folder["name"], "flags": folder["flags"],
                                  "total": total, "unread": unread})
                except Exception as exc:
                    stats.append({"name": folder["name"], "flags": folder["flags"],
                                  "total": None, "unread": None, "error": str(exc)})
            return {"account": self.settings.mail_username, "imap_host": self.settings.imap_host,
                    "folder_count": len(folders), "folders": stats}

    def get_folder_details(self, folder: str) -> dict[str, Any]:
        folder = self._folder(folder)
        with self.connection() as client:
            match = next((item for item in self._list_folders(client)
                          if item["name"] == folder), None)
            if match is None:
                raise ValueError(f"Folder {folder!r} does not exist.")
            total = self._select(client, folder)
            status, data = client.uid("SEARCH", None, "UNSEEN")
            self._check(status, data, "SEARCH UNSEEN")
            unread = len((data[0] or b"").split()) if data else 0
            return {**match, "total": total, "unread": unread}

    @classmethod
    def _flags(cls, metadata: bytes | str) -> list[str]:
        text = cls._imap_text(metadata)
        match = re.search(r"FLAGS\s+\(([^)]*)\)", text, re.IGNORECASE)
        return match.group(1).split() if match else []

    @classmethod
    def _search_uids(cls, data: Any) -> list[str]:
        if not data or data[0] is None:
            return []
        return cls._imap_text(data[0]).split()

    @classmethod
    def _capabilities(cls, client: imaplib.IMAP4) -> set[str]:
        return {cls._imap_text(item).strip().upper() for item in client.capabilities}

    @classmethod
    def _fetch_bytes(cls, data: Any) -> tuple[bytes, bytes]:
        for item in data or []:
            if isinstance(item, tuple) and len(item) >= 2:
                metadata_value, raw_value = item[0], item[1]
                metadata = metadata_value if isinstance(metadata_value, bytes) else cls._imap_text(metadata_value).encode("utf-8")
                raw = raw_value if isinstance(raw_value, bytes) else cls._imap_text(raw_value).encode("utf-8")
                if raw:
                    return metadata, raw
        raise RuntimeError("IMAP FETCH did not return message data.")

    def _fetch(self, client: imaplib.IMAP4, uid: str, headers_only: bool = False):
        uid = self._uid(uid)
        query = (
            "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER])"
            if headers_only
            else "(UID FLAGS RFC822.SIZE BODY.PEEK[])"
        )
        status, data = client.uid("FETCH", uid, query)
        self._check(status, data, "FETCH")
        metadata, raw = self._fetch_bytes(data)
        size_match = re.search(rb"RFC822.SIZE\s+(\d+)", metadata, re.IGNORECASE)
        size = int(size_match.group(1)) if size_match else len(raw)
        return raw, self._flags(metadata), size

    def read_email_headers(self, folder: str, uid: str) -> dict[str, Any]:
        with self.connection() as client:
            self._select(client, folder)
            raw, flags, size = self._fetch(client, uid, headers_only=True)
        parsed = parse_message(raw)
        return {"folder": folder, "uid": self._uid(uid), "flags": flags,
                "size_bytes": size, "headers": parsed["headers"]}

    def read_email(self, folder: str, uid: str, mark_as_read: bool = False) -> dict[str, Any]:
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=not mark_as_read)
            _, _, header_size = self._fetch(client, uid, headers_only=True)
            if header_size > self.settings.max_message_bytes:
                raise ValueError(
                    "Message exceeds MAIL_MAX_MESSAGE_BYTES; use read_email_headers instead."
                )
            raw, flags, size = self._fetch(client, uid)
            if mark_as_read and "\\Seen" not in flags:
                status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)")
                self._check(status, data, "STORE SEEN")
                flags.append("\\Seen")
        return {"folder": folder, "uid": uid, "flags": flags, "size_bytes": size,
                **parse_message(raw)}

    def search_emails(self, folder: str = "INBOX", sender: str = "", recipient: str = "",
                      subject: str = "", query: str = "", since: str = "", before: str = "",
                      unread_only: bool = False, read_only: bool = False,
                      flagged_only: bool = False, message_id: str = "",
                      has_attachments: bool | None = None, limit: int | None = None,
                      scan_limit: int = 500) -> dict[str, Any]:
        actual_limit = limit or self.settings.default_search_limit
        if not 1 <= actual_limit <= 100:
            raise ValueError("limit must be between 1 and 100.")
        if not 1 <= scan_limit <= 1000:
            raise ValueError("scan_limit must be between 1 and 1000.")
        if unread_only and read_only:
            raise ValueError("unread_only and read_only cannot both be true.")
        criteria: list[str] = ["ALL"]
        if sender:
            criteria += ["FROM", imap_quote(sender)]
        if recipient:
            quoted = imap_quote(recipient)
            criteria += ["OR", "TO", quoted, "CC", quoted]
        if subject:
            criteria += ["SUBJECT", imap_quote(subject)]
        if query:
            criteria += ["TEXT", imap_quote(query)]
        if unread_only:
            criteria.append("UNSEEN")
        if read_only:
            criteria.append("SEEN")
        if flagged_only:
            criteria.append("FLAGGED")
        if message_id:
            criteria += ["HEADER", "Message-ID", imap_quote(message_id)]
        for value, operator in ((since, "SINCE"), (before, "BEFORE")):
            if value:
                try:
                    parsed = date.fromisoformat(value)
                except ValueError as exc:
                    raise ValueError("Dates must use YYYY-MM-DD format.") from exc
                criteria += [operator, parsed.strftime("%d-%b-%Y")]
        with self.connection() as client:
            self._select(client, folder)
            status, data = client.uid("SEARCH", None, *criteria)
            self._check(status, data, "SEARCH")
            uids = self._search_uids(data)
            if not uids and any((sender, recipient, subject, query, message_id)):
                uids = self._fallback_search_uids(
                    client, sender=sender, recipient=recipient, subject=subject, query=query,
                    since=since, before=before, unread_only=unread_only, read_only=read_only,
                    flagged_only=flagged_only, message_id=message_id,
                    has_attachments=has_attachments, scan_limit=scan_limit,
                ) if data else []
            candidates = list(reversed(uids))
            if has_attachments is None:
                selected = candidates[:actual_limit]
                scan_truncated = len(candidates) > actual_limit
            else:
                selected = candidates[:scan_limit]
                scan_truncated = len(candidates) > scan_limit
            messages = []
            scanned = 0
            for uid in selected:
                try:
                    if has_attachments is None:
                        raw, flags, size = self._fetch(client, uid, headers_only=True)
                        parsed = parse_message(raw)
                    else:
                        # Fetch size and headers first. Do not download unusually large
                        # messages merely to inspect their MIME attachment structure.
                        _, flags, size = self._fetch(client, uid, headers_only=True)
                        if size > self.settings.max_message_bytes:
                            scanned += 1
                            continue
                        raw, flags, size = self._fetch(client, uid, headers_only=False)
                        parsed = parse_message(raw)
                    scanned += 1
                    found_attachments = bool(parsed["attachments"])
                    if has_attachments is not None and found_attachments != has_attachments:
                        continue
                    h = parsed["headers"]
                    messages.append({
                        "folder": folder, "uid": uid, "flags": flags, "size_bytes": size,
                        "from": h["from"], "to": h["to"], "cc": h["cc"],
                        "subject": h["subject"], "date": h["date"],
                        "message_id": h["message_id"],
                        "has_attachments": (
                            found_attachments if has_attachments is not None else None
                        ),
                    })
                except Exception:
                    scanned += 1
                    continue
            return {
                "folder": folder,
                "matched": len(messages) if has_attachments is not None else len(uids),
                "candidate_count": len(uids),
                "returned": len(messages),
                "scanned": scanned,
                "scan_truncated": scan_truncated,
                "limit": actual_limit,
                "messages": messages[:actual_limit],
            }

    def _fallback_search_uids(
        self,
        client: imaplib.IMAP4,
        *,
        sender: str,
        recipient: str,
        subject: str,
        query: str,
        since: str,
        before: str,
        unread_only: bool,
        read_only: bool,
        flagged_only: bool,
        message_id: str,
        has_attachments: bool | None,
        scan_limit: int,
    ) -> list[str]:
        """Bounded local fallback for IMAP servers with unreliable SEARCH matching."""
        from email.utils import parsedate_to_datetime

        status, data = client.uid("SEARCH", None, "ALL")
        self._check(status, data, "SEARCH ALL fallback")
        all_uids = list(reversed(self._search_uids(data)))[:scan_limit]
        matched: list[str] = []
        for uid in all_uids:
            try:
                raw, flags, size = self._fetch(client, uid, headers_only=True)
                parsed = parse_message(raw)
                headers = parsed["headers"]
                from_text = " ".join(
                    f'{item.get("name", "")} {item.get("email", "")}'
                    for item in headers.get("from", [])
                ).casefold()
                recipients = headers.get("to", []) + headers.get("cc", [])
                recipient_text = " ".join(
                    f'{item.get("name", "")} {item.get("email", "")}' for item in recipients
                ).casefold()
                if sender and sender.casefold() not in from_text:
                    continue
                if recipient and recipient.casefold() not in recipient_text:
                    continue
                if subject and subject.casefold() not in headers.get("subject", "").casefold():
                    continue
                if message_id and message_id.casefold() not in headers.get("message_id", "").casefold():
                    continue
                seen = "\\Seen" in flags
                if unread_only and seen:
                    continue
                if read_only and not seen:
                    continue
                if flagged_only and "\\Flagged" not in flags:
                    continue
                if since or before:
                    try:
                        message_date = parsedate_to_datetime(headers.get("date", "")).date()
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if since and message_date.isoformat() < since:
                        continue
                    if before and message_date.isoformat() >= before:
                        continue
                if query or has_attachments is not None:
                    if size > self.settings.max_message_bytes:
                        continue
                    full_raw, _, _ = self._fetch(client, uid, headers_only=False)
                    full = parse_message(full_raw)
                    if has_attachments is not None and bool(full["attachments"]) != has_attachments:
                        continue
                    if query:
                        haystack = " ".join((
                            headers.get("subject", ""),
                            headers.get("message_id", ""),
                            full.get("text_body", ""),
                            full.get("html_body", ""),
                        )).casefold()
                        if query.casefold() not in haystack:
                            continue
                matched.append(uid)
            except Exception:
                continue
        return matched

    def _message_id_for_uid(self, client: imaplib.IMAP4, folder: str, uid: str) -> str:
        self._select(client, folder)
        raw, _, _ = self._fetch(client, uid, headers_only=True)
        return parse_message(raw)["headers"].get("message_id", "")

    def _find_uid_by_message_id(
        self, client: imaplib.IMAP4, folder: str, message_id: str
    ) -> str | None:
        if not message_id:
            return None
        self._select(client, folder)
        status, data = client.uid("SEARCH", None, "HEADER", "Message-ID", imap_quote(message_id))
        self._check(status, data, "SEARCH copied Message-ID")
        found = self._search_uids(data)
        return found[-1] if found else None

    def _set_flag(self, folder: str, uid: str, flag: str, action: str) -> dict[str, Any]:
        if flag not in {"\\Seen", "\\Flagged"} or action not in {"+", "-"}:
            raise ValueError("Unsupported flag operation.")
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=False)
            status, data = client.uid("STORE", uid, f"{action}FLAGS.SILENT", f"({flag})")
            self._check(status, data, "STORE")
        return {"success": True, "folder": folder, "uid": uid, "flag": flag, "action": action}

    def mark_as_read(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Seen", "+")

    def mark_as_unread(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Seen", "-")

    def star_email(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Flagged", "+")

    def unstar_email(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Flagged", "-")

    def create_folder(self, folder: str) -> dict[str, Any]:
        folder = self._folder(folder)
        with self.connection() as client:
            if any(item["name"] == folder for item in self._list_folders(client)):
                return {"success": True, "folder": folder, "already_existed": True}
            status, data = client.create(folder)
            self._check(status, data, "CREATE")
        return {"success": True, "folder": folder, "already_existed": False}

    def rename_folder(self, old_folder: str, new_folder: str):
        old_folder, new_folder = self._folder(old_folder), self._folder(new_folder)
        if old_folder.upper() == "INBOX":
            raise ValueError("INBOX cannot be renamed.")
        with self.connection() as client:
            status, data = client.rename(old_folder, new_folder)
            self._check(status, data, "RENAME")
        return {"success": True, "old_folder": old_folder, "new_folder": new_folder}

    def delete_folder(self, folder: str, confirmed: bool = False):
        folder = self._folder(folder)
        if not confirmed:
            raise ValueError("Set confirmed=true to delete a folder.")
        protected = {
            "inbox",
            self.settings.sent_folder.lower(),
            self.settings.drafts_folder.lower(),
            self.settings.trash_folder.lower(),
            self.settings.junk_folder.lower(),
        }
        if folder.lower() in protected:
            raise ValueError("Refusing to delete a protected system folder.")
        with self.connection() as client:
            status, data = client.delete(folder)
            self._check(status, data, "DELETE folder")
        return {"success": True, "folder": folder}

    def copy_email(self, folder: str, uid: str, destination: str):
        uid = self._uid(uid)
        destination = self._folder(destination)
        with self.connection() as client:
            message_id = self._message_id_for_uid(client, folder, uid)
            self._select(client, folder, readonly=False)
            status, data = client.uid("COPY", uid, imap_quote(destination))
            self._check(status, data, "COPY")
            destination_uid = self._find_uid_by_message_id(client, destination, message_id)
        return {
            "success": True,
            "uid": destination_uid or uid,
            "source_uid": uid,
            "destination_uid": destination_uid,
            "from_folder": folder,
            "to_folder": destination,
        }

    def move_email(self, folder: str, uid: str, destination: str):
        uid = self._uid(uid)
        destination = self._folder(destination)
        if folder == destination:
            raise ValueError("Source and destination folders are identical.")
        with self.connection() as client:
            message_id = self._message_id_for_uid(client, folder, uid)
            self._select(client, folder, readonly=False)
            caps = self._capabilities(client)
            if "MOVE" in caps:
                status, data = client.uid("MOVE", uid, imap_quote(destination))
                self._check(status, data, "MOVE")
                method = "UID MOVE"
            elif "UIDPLUS" in caps:
                status, data = client.uid("COPY", uid, imap_quote(destination))
                self._check(status, data, "COPY")
                status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\Deleted)")
                self._check(status, data, "STORE DELETED")
                status, data = client.uid("EXPUNGE", uid)
                self._check(status, data, "UID EXPUNGE")
                method = "UID COPY + UID EXPUNGE"
            else:
                raise RuntimeError(
                    "Server lacks UID MOVE and UIDPLUS; move refused to protect other messages."
                )
            destination_uid = self._find_uid_by_message_id(client, destination, message_id)
        return {
            "success": True,
            "uid": destination_uid or uid,
            "source_uid": uid,
            "destination_uid": destination_uid,
            "from_folder": folder,
            "to_folder": destination,
            "method": method,
        }

    def archive_email(self, folder: str, uid: str):
        archive = self.settings.archive_folder
        if not any(item["name"].lower() == archive.lower() for item in self.list_folders()):
            self.create_folder(archive)
        return self.move_email(folder, uid, archive)

    def trash_email(self, folder: str, uid: str):
        return self.move_email(folder, uid, self.settings.trash_folder)

    def restore_email(self, uid: str, destination: str = "INBOX"):
        return self.move_email(self.settings.trash_folder, uid, destination)

    def delete_email(self, folder: str, uid: str, confirmed: bool = False):
        if not self.settings.allow_permanent_delete:
            raise PermissionError("Permanent deletion is disabled. Use trash_email instead.")
        if not confirmed:
            raise ValueError("Set confirmed=true to permanently delete this email.")
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=False)
            caps = self._capabilities(client)
            if "UIDPLUS" not in caps:
                raise RuntimeError("UIDPLUS is required for safe permanent deletion.")
            status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\Deleted)")
            self._check(status, data, "STORE DELETED")
            status, data = client.uid("EXPUNGE", uid)
            self._check(status, data, "UID EXPUNGE")
        return {"success": True, "folder": folder, "uid": uid, "permanently_deleted": True}

    def list_attachments(self, folder: str, uid: str):
        result = self.read_email(folder, uid)
        return {"folder": folder, "uid": result["uid"], "attachments": result["attachments"]}

    def get_attachment_details(self, folder: str, uid: str, part_index: int):
        if part_index < 1:
            raise ValueError("part_index must be positive.")
        items = self.list_attachments(folder, uid)["attachments"]
        for item in items:
            if item["part_index"] == part_index:
                return item
        raise ValueError("Attachment part_index not found.")

    def download_attachment(self, folder: str, uid: str, part_index: int):
        if part_index < 1:
            raise ValueError("part_index must be positive.")
        with self.connection() as client:
            self._select(client, folder)
            _, _, header_size = self._fetch(client, uid, headers_only=True)
            if header_size > self.settings.max_message_bytes:
                raise ValueError(
                    "Message exceeds MAIL_MAX_MESSAGE_BYTES; attachment download refused."
                )
            raw, _, size = self._fetch(client, uid)
        if size > self.settings.max_message_bytes:
            raise ValueError("Message exceeds MAIL_MAX_MESSAGE_BYTES.")
        message = BytesParser(policy=policy.default).parsebytes(raw)
        parts = message.walk() if message.is_multipart() else [message]
        for index, part in enumerate(parts, start=1):
            if index != part_index:
                continue
            if part.get_content_disposition() != "attachment" and not part.get_filename():
                raise ValueError("Selected MIME part is not an attachment.")
            payload = part.get_payload(decode=True) or b""
            if len(payload) > self.settings.max_attachment_bytes:
                raise ValueError("Attachment exceeds MAIL_MAX_ATTACHMENT_BYTES.")
            return {"folder": folder, "uid": self._uid(uid), "part_index": part_index,
                    "filename": safe_filename(part.get_filename()),
                    "content_type": part.get_content_type(), "size_bytes": len(payload),
                    "content_base64": base64.b64encode(payload).decode("ascii")}
        raise ValueError("MIME part index not found.")

    def _search_header(self, client, folder: str, header: str, value: str):
        self._select(client, folder)
        status, data = client.uid("SEARCH", None, "HEADER", header, imap_quote(value))
        self._check(status, data, "SEARCH HEADER")
        return self._search_uids(data)

    def get_email_thread(self, folder: str, uid: str, max_messages: int = 30):
        if not 1 <= max_messages <= 100:
            raise ValueError("max_messages must be between 1 and 100.")
        original = self.read_email_headers(folder, uid)
        h = original["headers"]
        related = set(re.findall(r"<[^>]+>", " ".join([
            h.get("message_id", ""), h.get("in_reply_to", ""), h.get("references", "")
        ])))
        candidates = {(folder, self._uid(uid))}
        if related:
            with self.connection() as client:
                for folder_info in self._list_folders(client):
                    for ref in list(related)[:20]:
                        for header in ("Message-ID", "In-Reply-To", "References"):
                            try:
                                found = self._search_header(
                                    client, folder_info["name"], header, ref
                                )
                                candidates.update((folder_info["name"], value) for value in found)
                            except Exception:
                                continue
                            if len(candidates) >= max_messages:
                                break
                        if len(candidates) >= max_messages:
                            break
                    if len(candidates) >= max_messages:
                        break
        messages = []
        for candidate_folder, candidate_uid in list(candidates)[:max_messages]:
            try:
                item = self.read_email_headers(candidate_folder, candidate_uid)
                ih = item["headers"]
                related_text = " ".join([ih.get("message_id", ""), ih.get("in_reply_to", ""),
                                         ih.get("references", "")])
                if (candidate_folder, candidate_uid) == (folder, self._uid(uid)) or any(
                    ref in related_text for ref in related
                ):
                    messages.append(item)
            except Exception:
                continue
        messages.sort(key=lambda item: item.get("headers", {}).get("date", ""))
        return {"matched": len(messages), "messages": messages}

    def bulk_mark(self, folder: str, uids: list[str], read: bool):
        if not uids or len(uids) > 100:
            raise ValueError("Provide between 1 and 100 UIDs.")
        results = []
        for uid in uids:
            try:
                self.mark_as_read(folder, uid) if read else self.mark_as_unread(folder, uid)
                results.append({"uid": uid, "success": True})
            except Exception as exc:
                results.append({"uid": uid, "success": False, "error": str(exc)})
        return {"results": results, "succeeded": sum(1 for item in results if item["success"])}

    def bulk_move(self, folder: str, uids: list[str], destination: str):
        if not uids or len(uids) > 100:
            raise ValueError("Provide between 1 and 100 UIDs.")
        results = []
        for uid in uids:
            try:
                self.move_email(folder, uid, destination)
                results.append({"uid": uid, "success": True})
            except Exception as exc:
                results.append({"uid": uid, "success": False, "error": str(exc)})
        return {"results": results, "succeeded": sum(1 for item in results if item["success"])}

    def bulk_trash(self, folder: str, uids: list[str]):
        return self.bulk_move(folder, uids, self.settings.trash_folder)

    def subscribe_folder(self, folder: str, subscribe: bool = True):
        with self.connection() as client:
            command = client.subscribe if subscribe else client.unsubscribe
            status, data = command(self._folder(folder))
            self._check(status, data, "SUBSCRIBE")
        return {"success": True, "folder": folder, "subscribed": subscribe}
, text)
        if not match:
            return {"name": text, "flags": [], "delimiter": None, "raw": text}
        delimiter = match.group(2)
        name = match.group(3).strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        return {
            "name": name,
            "flags": match.group(1).split(),
            "delimiter": None if delimiter == "NIL" else delimiter[1:-1],
            "raw": text,
        }

    def _list_folders(self, client: imaplib.IMAP4) -> list[dict[str, Any]]:
        status, data = client.list()
        self._check(status, data, "LIST")
        return [self._decode_folder(item) for item in data or [] if isinstance(item, (bytes, str))]

    def list_folders(self) -> list[dict[str, Any]]:
        with self.connection() as client:
            return self._list_folders(client)

    def _find_special(self, client: imaplib.IMAP4, flag: str, fallback: str) -> str:
        for folder in self._list_folders(client):
            if flag.lower() in [item.lower() for item in folder["flags"]]:
                return folder["name"]
        return fallback

    def find_special_folder(self, flag: str, fallback: str) -> str:
        """Resolve an IMAP special-use folder, falling back to configured name."""
        with self.connection() as client:
            return self._find_special(client, flag, fallback)

    def get_mailbox_status(self) -> dict[str, Any]:
        with self.connection() as client:
            folders = self._list_folders(client)
            stats = []
            for folder in folders:
                try:
                    total = self._select(client, folder["name"])
                    status, data = client.uid("SEARCH", None, "UNSEEN")
                    self._check(status, data, "SEARCH UNSEEN")
                    unread = len((data[0] or b"").split()) if data else 0
                    stats.append({"name": folder["name"], "flags": folder["flags"],
                                  "total": total, "unread": unread})
                except Exception as exc:
                    stats.append({"name": folder["name"], "flags": folder["flags"],
                                  "total": None, "unread": None, "error": str(exc)})
            return {"account": self.settings.mail_username, "imap_host": self.settings.imap_host,
                    "folder_count": len(folders), "folders": stats}

    def get_folder_details(self, folder: str) -> dict[str, Any]:
        folder = self._folder(folder)
        with self.connection() as client:
            match = next((item for item in self._list_folders(client)
                          if item["name"] == folder), None)
            if match is None:
                raise ValueError(f"Folder {folder!r} does not exist.")
            total = self._select(client, folder)
            status, data = client.uid("SEARCH", None, "UNSEEN")
            self._check(status, data, "SEARCH UNSEEN")
            unread = len((data[0] or b"").split()) if data else 0
            return {**match, "total": total, "unread": unread}

    @classmethod
    def _flags(cls, metadata: bytes | str) -> list[str]:
        text = cls._imap_text(metadata)
        match = re.search(r"FLAGS\\s+\\(([^)]*)\\)", text, re.IGNORECASE)
        return match.group(1).split() if match else []

    @classmethod
    def _search_uids(cls, data: Any) -> list[str]:
        if not data or data[0] is None:
            return []
        return cls._imap_text(data[0]).split()

    @classmethod
    def _capabilities(cls, client: imaplib.IMAP4) -> set[str]:
        return {cls._imap_text(item).strip().upper() for item in client.capabilities}

    @classmethod
    def _fetch_bytes(cls, data: Any) -> tuple[bytes, bytes]:
        for item in data or []:
            if isinstance(item, tuple) and len(item) >= 2:
                metadata_value, raw_value = item[0], item[1]
                metadata = metadata_value if isinstance(metadata_value, bytes) else cls._imap_text(metadata_value).encode("utf-8")
                raw = raw_value if isinstance(raw_value, bytes) else cls._imap_text(raw_value).encode("utf-8")
                if raw:
                    return metadata, raw
        raise RuntimeError("IMAP FETCH did not return message data.")

    def _fetch(self, client: imaplib.IMAP4, uid: str, headers_only: bool = False):
        uid = self._uid(uid)
        query = (
            "(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER])"
            if headers_only
            else "(UID FLAGS RFC822.SIZE BODY.PEEK[])"
        )
        status, data = client.uid("FETCH", uid, query)
        self._check(status, data, "FETCH")
        metadata, raw = self._fetch_bytes(data)
        size_match = re.search(rb"RFC822.SIZE\s+(\d+)", metadata, re.IGNORECASE)
        size = int(size_match.group(1)) if size_match else len(raw)
        return raw, self._flags(metadata), size

    def read_email_headers(self, folder: str, uid: str) -> dict[str, Any]:
        with self.connection() as client:
            self._select(client, folder)
            raw, flags, size = self._fetch(client, uid, headers_only=True)
        parsed = parse_message(raw)
        return {"folder": folder, "uid": self._uid(uid), "flags": flags,
                "size_bytes": size, "headers": parsed["headers"]}

    def read_email(self, folder: str, uid: str, mark_as_read: bool = False) -> dict[str, Any]:
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=not mark_as_read)
            _, _, header_size = self._fetch(client, uid, headers_only=True)
            if header_size > self.settings.max_message_bytes:
                raise ValueError(
                    "Message exceeds MAIL_MAX_MESSAGE_BYTES; use read_email_headers instead."
                )
            raw, flags, size = self._fetch(client, uid)
            if mark_as_read and "\\Seen" not in flags:
                status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)")
                self._check(status, data, "STORE SEEN")
                flags.append("\\Seen")
        return {"folder": folder, "uid": uid, "flags": flags, "size_bytes": size,
                **parse_message(raw)}

    def search_emails(self, folder: str = "INBOX", sender: str = "", recipient: str = "",
                      subject: str = "", query: str = "", since: str = "", before: str = "",
                      unread_only: bool = False, read_only: bool = False,
                      flagged_only: bool = False, message_id: str = "",
                      has_attachments: bool | None = None, limit: int | None = None,
                      scan_limit: int = 500) -> dict[str, Any]:
        actual_limit = limit or self.settings.default_search_limit
        if not 1 <= actual_limit <= 100:
            raise ValueError("limit must be between 1 and 100.")
        if not 1 <= scan_limit <= 1000:
            raise ValueError("scan_limit must be between 1 and 1000.")
        if unread_only and read_only:
            raise ValueError("unread_only and read_only cannot both be true.")
        criteria: list[str] = ["ALL"]
        if sender:
            criteria += ["FROM", imap_quote(sender)]
        if recipient:
            quoted = imap_quote(recipient)
            criteria += ["OR", "TO", quoted, "CC", quoted]
        if subject:
            criteria += ["SUBJECT", imap_quote(subject)]
        if query:
            criteria += ["TEXT", imap_quote(query)]
        if unread_only:
            criteria.append("UNSEEN")
        if read_only:
            criteria.append("SEEN")
        if flagged_only:
            criteria.append("FLAGGED")
        if message_id:
            criteria += ["HEADER", "Message-ID", imap_quote(message_id)]
        for value, operator in ((since, "SINCE"), (before, "BEFORE")):
            if value:
                try:
                    parsed = date.fromisoformat(value)
                except ValueError as exc:
                    raise ValueError("Dates must use YYYY-MM-DD format.") from exc
                criteria += [operator, parsed.strftime("%d-%b-%Y")]
        with self.connection() as client:
            self._select(client, folder)
            status, data = client.uid("SEARCH", None, *criteria)
            self._check(status, data, "SEARCH")
            uids = self._search_uids(data)
            if not uids and any((sender, recipient, subject, query, message_id)):
                uids = self._fallback_search_uids(
                    client, sender=sender, recipient=recipient, subject=subject, query=query,
                    since=since, before=before, unread_only=unread_only, read_only=read_only,
                    flagged_only=flagged_only, message_id=message_id,
                    has_attachments=has_attachments, scan_limit=scan_limit,
                ) if data else []
            candidates = list(reversed(uids))
            if has_attachments is None:
                selected = candidates[:actual_limit]
                scan_truncated = len(candidates) > actual_limit
            else:
                selected = candidates[:scan_limit]
                scan_truncated = len(candidates) > scan_limit
            messages = []
            scanned = 0
            for uid in selected:
                try:
                    if has_attachments is None:
                        raw, flags, size = self._fetch(client, uid, headers_only=True)
                        parsed = parse_message(raw)
                    else:
                        # Fetch size and headers first. Do not download unusually large
                        # messages merely to inspect their MIME attachment structure.
                        _, flags, size = self._fetch(client, uid, headers_only=True)
                        if size > self.settings.max_message_bytes:
                            scanned += 1
                            continue
                        raw, flags, size = self._fetch(client, uid, headers_only=False)
                        parsed = parse_message(raw)
                    scanned += 1
                    found_attachments = bool(parsed["attachments"])
                    if has_attachments is not None and found_attachments != has_attachments:
                        continue
                    h = parsed["headers"]
                    messages.append({
                        "folder": folder, "uid": uid, "flags": flags, "size_bytes": size,
                        "from": h["from"], "to": h["to"], "cc": h["cc"],
                        "subject": h["subject"], "date": h["date"],
                        "message_id": h["message_id"],
                        "has_attachments": (
                            found_attachments if has_attachments is not None else None
                        ),
                    })
                except Exception:
                    scanned += 1
                    continue
            return {
                "folder": folder,
                "matched": len(messages) if has_attachments is not None else len(uids),
                "candidate_count": len(uids),
                "returned": len(messages),
                "scanned": scanned,
                "scan_truncated": scan_truncated,
                "limit": actual_limit,
                "messages": messages[:actual_limit],
            }

    def _fallback_search_uids(
        self,
        client: imaplib.IMAP4,
        *,
        sender: str,
        recipient: str,
        subject: str,
        query: str,
        since: str,
        before: str,
        unread_only: bool,
        read_only: bool,
        flagged_only: bool,
        message_id: str,
        has_attachments: bool | None,
        scan_limit: int,
    ) -> list[str]:
        """Bounded local fallback for IMAP servers with unreliable SEARCH matching."""
        from email.utils import parsedate_to_datetime

        status, data = client.uid("SEARCH", None, "ALL")
        self._check(status, data, "SEARCH ALL fallback")
        all_uids = list(reversed(self._search_uids(data)))[:scan_limit]
        matched: list[str] = []
        for uid in all_uids:
            try:
                raw, flags, size = self._fetch(client, uid, headers_only=True)
                parsed = parse_message(raw)
                headers = parsed["headers"]
                from_text = " ".join(
                    f'{item.get("name", "")} {item.get("email", "")}'
                    for item in headers.get("from", [])
                ).casefold()
                recipients = headers.get("to", []) + headers.get("cc", [])
                recipient_text = " ".join(
                    f'{item.get("name", "")} {item.get("email", "")}' for item in recipients
                ).casefold()
                if sender and sender.casefold() not in from_text:
                    continue
                if recipient and recipient.casefold() not in recipient_text:
                    continue
                if subject and subject.casefold() not in headers.get("subject", "").casefold():
                    continue
                if message_id and message_id.casefold() not in headers.get("message_id", "").casefold():
                    continue
                seen = "\\Seen" in flags
                if unread_only and seen:
                    continue
                if read_only and not seen:
                    continue
                if flagged_only and "\\Flagged" not in flags:
                    continue
                if since or before:
                    try:
                        message_date = parsedate_to_datetime(headers.get("date", "")).date()
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if since and message_date.isoformat() < since:
                        continue
                    if before and message_date.isoformat() >= before:
                        continue
                if query or has_attachments is not None:
                    if size > self.settings.max_message_bytes:
                        continue
                    full_raw, _, _ = self._fetch(client, uid, headers_only=False)
                    full = parse_message(full_raw)
                    if has_attachments is not None and bool(full["attachments"]) != has_attachments:
                        continue
                    if query:
                        haystack = " ".join((
                            headers.get("subject", ""),
                            headers.get("message_id", ""),
                            full.get("text_body", ""),
                            full.get("html_body", ""),
                        )).casefold()
                        if query.casefold() not in haystack:
                            continue
                matched.append(uid)
            except Exception:
                continue
        return matched

    def _message_id_for_uid(self, client: imaplib.IMAP4, folder: str, uid: str) -> str:
        self._select(client, folder)
        raw, _, _ = self._fetch(client, uid, headers_only=True)
        return parse_message(raw)["headers"].get("message_id", "")

    def _find_uid_by_message_id(
        self, client: imaplib.IMAP4, folder: str, message_id: str
    ) -> str | None:
        if not message_id:
            return None
        self._select(client, folder)
        status, data = client.uid("SEARCH", None, "HEADER", "Message-ID", imap_quote(message_id))
        self._check(status, data, "SEARCH copied Message-ID")
        found = self._search_uids(data)
        return found[-1] if found else None

    def _set_flag(self, folder: str, uid: str, flag: str, action: str) -> dict[str, Any]:
        if flag not in {"\\Seen", "\\Flagged"} or action not in {"+", "-"}:
            raise ValueError("Unsupported flag operation.")
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=False)
            status, data = client.uid("STORE", uid, f"{action}FLAGS.SILENT", f"({flag})")
            self._check(status, data, "STORE")
        return {"success": True, "folder": folder, "uid": uid, "flag": flag, "action": action}

    def mark_as_read(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Seen", "+")

    def mark_as_unread(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Seen", "-")

    def star_email(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Flagged", "+")

    def unstar_email(self, folder: str, uid: str):
        return self._set_flag(folder, uid, "\\Flagged", "-")

    def create_folder(self, folder: str) -> dict[str, Any]:
        folder = self._folder(folder)
        with self.connection() as client:
            if any(item["name"] == folder for item in self._list_folders(client)):
                return {"success": True, "folder": folder, "already_existed": True}
            status, data = client.create(folder)
            self._check(status, data, "CREATE")
        return {"success": True, "folder": folder, "already_existed": False}

    def rename_folder(self, old_folder: str, new_folder: str):
        old_folder, new_folder = self._folder(old_folder), self._folder(new_folder)
        if old_folder.upper() == "INBOX":
            raise ValueError("INBOX cannot be renamed.")
        with self.connection() as client:
            status, data = client.rename(old_folder, new_folder)
            self._check(status, data, "RENAME")
        return {"success": True, "old_folder": old_folder, "new_folder": new_folder}

    def delete_folder(self, folder: str, confirmed: bool = False):
        folder = self._folder(folder)
        if not confirmed:
            raise ValueError("Set confirmed=true to delete a folder.")
        protected = {
            "inbox",
            self.settings.sent_folder.lower(),
            self.settings.drafts_folder.lower(),
            self.settings.trash_folder.lower(),
            self.settings.junk_folder.lower(),
        }
        if folder.lower() in protected:
            raise ValueError("Refusing to delete a protected system folder.")
        with self.connection() as client:
            status, data = client.delete(folder)
            self._check(status, data, "DELETE folder")
        return {"success": True, "folder": folder}

    def copy_email(self, folder: str, uid: str, destination: str):
        uid = self._uid(uid)
        destination = self._folder(destination)
        with self.connection() as client:
            message_id = self._message_id_for_uid(client, folder, uid)
            self._select(client, folder, readonly=False)
            status, data = client.uid("COPY", uid, imap_quote(destination))
            self._check(status, data, "COPY")
            destination_uid = self._find_uid_by_message_id(client, destination, message_id)
        return {
            "success": True,
            "uid": destination_uid or uid,
            "source_uid": uid,
            "destination_uid": destination_uid,
            "from_folder": folder,
            "to_folder": destination,
        }

    def move_email(self, folder: str, uid: str, destination: str):
        uid = self._uid(uid)
        destination = self._folder(destination)
        if folder == destination:
            raise ValueError("Source and destination folders are identical.")
        with self.connection() as client:
            message_id = self._message_id_for_uid(client, folder, uid)
            self._select(client, folder, readonly=False)
            caps = self._capabilities(client)
            if "MOVE" in caps:
                status, data = client.uid("MOVE", uid, imap_quote(destination))
                self._check(status, data, "MOVE")
                method = "UID MOVE"
            elif "UIDPLUS" in caps:
                status, data = client.uid("COPY", uid, imap_quote(destination))
                self._check(status, data, "COPY")
                status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\\Deleted)")
                self._check(status, data, "STORE DELETED")
                status, data = client.uid("EXPUNGE", uid)
                self._check(status, data, "UID EXPUNGE")
                method = "UID COPY + UID EXPUNGE"
            else:
                raise RuntimeError(
                    "Server lacks UID MOVE and UIDPLUS; move refused to protect other messages."
                )
            destination_uid = self._find_uid_by_message_id(client, destination, message_id)
        return {
            "success": True,
            "uid": destination_uid or uid,
            "source_uid": uid,
            "destination_uid": destination_uid,
            "from_folder": folder,
            "to_folder": destination,
            "method": method,
        }

    def archive_email(self, folder: str, uid: str):
        archive = self.settings.archive_folder
        if not any(item["name"].lower() == archive.lower() for item in self.list_folders()):
            self.create_folder(archive)
        return self.move_email(folder, uid, archive)

    def trash_email(self, folder: str, uid: str):
        return self.move_email(folder, uid, self.settings.trash_folder)

    def restore_email(self, uid: str, destination: str = "INBOX"):
        return self.move_email(self.settings.trash_folder, uid, destination)

    def delete_email(self, folder: str, uid: str, confirmed: bool = False):
        if not self.settings.allow_permanent_delete:
            raise PermissionError("Permanent deletion is disabled. Use trash_email instead.")
        if not confirmed:
            raise ValueError("Set confirmed=true to permanently delete this email.")
        uid = self._uid(uid)
        with self.connection() as client:
            self._select(client, folder, readonly=False)
            caps = self._capabilities(client)
            if "UIDPLUS" not in caps:
                raise RuntimeError("UIDPLUS is required for safe permanent deletion.")
            status, data = client.uid("STORE", uid, "+FLAGS.SILENT", r"(\Deleted)")
            self._check(status, data, "STORE DELETED")
            status, data = client.uid("EXPUNGE", uid)
            self._check(status, data, "UID EXPUNGE")
        return {"success": True, "folder": folder, "uid": uid, "permanently_deleted": True}

    def list_attachments(self, folder: str, uid: str):
        result = self.read_email(folder, uid)
        return {"folder": folder, "uid": result["uid"], "attachments": result["attachments"]}

    def get_attachment_details(self, folder: str, uid: str, part_index: int):
        if part_index < 1:
            raise ValueError("part_index must be positive.")
        items = self.list_attachments(folder, uid)["attachments"]
        for item in items:
            if item["part_index"] == part_index:
                return item
        raise ValueError("Attachment part_index not found.")

    def download_attachment(self, folder: str, uid: str, part_index: int):
        if part_index < 1:
            raise ValueError("part_index must be positive.")
        with self.connection() as client:
            self._select(client, folder)
            _, _, header_size = self._fetch(client, uid, headers_only=True)
            if header_size > self.settings.max_message_bytes:
                raise ValueError(
                    "Message exceeds MAIL_MAX_MESSAGE_BYTES; attachment download refused."
                )
            raw, _, size = self._fetch(client, uid)
        if size > self.settings.max_message_bytes:
            raise ValueError("Message exceeds MAIL_MAX_MESSAGE_BYTES.")
        message = BytesParser(policy=policy.default).parsebytes(raw)
        parts = message.walk() if message.is_multipart() else [message]
        for index, part in enumerate(parts, start=1):
            if index != part_index:
                continue
            if part.get_content_disposition() != "attachment" and not part.get_filename():
                raise ValueError("Selected MIME part is not an attachment.")
            payload = part.get_payload(decode=True) or b""
            if len(payload) > self.settings.max_attachment_bytes:
                raise ValueError("Attachment exceeds MAIL_MAX_ATTACHMENT_BYTES.")
            return {"folder": folder, "uid": self._uid(uid), "part_index": part_index,
                    "filename": safe_filename(part.get_filename()),
                    "content_type": part.get_content_type(), "size_bytes": len(payload),
                    "content_base64": base64.b64encode(payload).decode("ascii")}
        raise ValueError("MIME part index not found.")

    def _search_header(self, client, folder: str, header: str, value: str):
        self._select(client, folder)
        status, data = client.uid("SEARCH", None, "HEADER", header, imap_quote(value))
        self._check(status, data, "SEARCH HEADER")
        return self._search_uids(data)

    def get_email_thread(self, folder: str, uid: str, max_messages: int = 30):
        if not 1 <= max_messages <= 100:
            raise ValueError("max_messages must be between 1 and 100.")
        original = self.read_email_headers(folder, uid)
        h = original["headers"]
        related = set(re.findall(r"<[^>]+>", " ".join([
            h.get("message_id", ""), h.get("in_reply_to", ""), h.get("references", "")
        ])))
        candidates = {(folder, self._uid(uid))}
        if related:
            with self.connection() as client:
                for folder_info in self._list_folders(client):
                    for ref in list(related)[:20]:
                        for header in ("Message-ID", "In-Reply-To", "References"):
                            try:
                                found = self._search_header(
                                    client, folder_info["name"], header, ref
                                )
                                candidates.update((folder_info["name"], value) for value in found)
                            except Exception:
                                continue
                            if len(candidates) >= max_messages:
                                break
                        if len(candidates) >= max_messages:
                            break
                    if len(candidates) >= max_messages:
                        break
        messages = []
        for candidate_folder, candidate_uid in list(candidates)[:max_messages]:
            try:
                item = self.read_email_headers(candidate_folder, candidate_uid)
                ih = item["headers"]
                related_text = " ".join([ih.get("message_id", ""), ih.get("in_reply_to", ""),
                                         ih.get("references", "")])
                if (candidate_folder, candidate_uid) == (folder, self._uid(uid)) or any(
                    ref in related_text for ref in related
                ):
                    messages.append(item)
            except Exception:
                continue
        messages.sort(key=lambda item: item.get("headers", {}).get("date", ""))
        return {"matched": len(messages), "messages": messages}

    def bulk_mark(self, folder: str, uids: list[str], read: bool):
        if not uids or len(uids) > 100:
            raise ValueError("Provide between 1 and 100 UIDs.")
        results = []
        for uid in uids:
            try:
                self.mark_as_read(folder, uid) if read else self.mark_as_unread(folder, uid)
                results.append({"uid": uid, "success": True})
            except Exception as exc:
                results.append({"uid": uid, "success": False, "error": str(exc)})
        return {"results": results, "succeeded": sum(1 for item in results if item["success"])}

    def bulk_move(self, folder: str, uids: list[str], destination: str):
        if not uids or len(uids) > 100:
            raise ValueError("Provide between 1 and 100 UIDs.")
        results = []
        for uid in uids:
            try:
                self.move_email(folder, uid, destination)
                results.append({"uid": uid, "success": True})
            except Exception as exc:
                results.append({"uid": uid, "success": False, "error": str(exc)})
        return {"results": results, "succeeded": sum(1 for item in results if item["success"])}

    def bulk_trash(self, folder: str, uids: list[str]):
        return self.bulk_move(folder, uids, self.settings.trash_folder)

    def subscribe_folder(self, folder: str, subscribe: bool = True):
        with self.connection() as client:
            command = client.subscribe if subscribe else client.unsubscribe
            status, data = command(self._folder(folder))
            self._check(status, data, "SUBSCRIBE")
        return {"success": True, "folder": folder, "subscribed": subscribe}
