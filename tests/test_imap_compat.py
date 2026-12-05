from contextlib import nullcontext
from email.message import EmailMessage
from types import SimpleNamespace

from roundcube_mcp.imap_service import IMAPService


class FakeIMAP:
    capabilities = (b"IMAP4REV1", "UIDPLUS", b"MOVE")

    def __init__(self, messages=None):
        self.messages = messages or {}
        self.selected = "INBOX"

    def select(self, folder, readonly=True):
        self.selected = folder
        return "OK", [b"1"]

    def uid(self, command, *args):
        command = command.upper()
        if command == "SEARCH":
            if args[-1] == "ALL":
                return "OK", [b" ".join(uid.encode() for uid in self.messages)]
            if "HEADER" in args:
                return "OK", [b"42"]
            return "OK", [b""]
        if command == "FETCH":
            uid = str(args[0])
            raw = self.messages.get(uid)
            if raw is None:
                raw = next(iter(self.messages.values()))
            metadata = (
                f"{uid} (UID {uid} FLAGS (\\\\Seen) RFC822.SIZE {len(raw)})"
            ).encode()
            return "OK", [(metadata, raw)]
        if command in {"COPY", "MOVE", "STORE", "EXPUNGE"}:
            return "OK", [b"completed"]
        raise AssertionError(f"Unexpected UID command: {command}")


def make_message(subject="A searchable subject", body="Unique body text"):
    message = EmailMessage()
    message["From"] = "Oraforge <sender@example.com>"
    message["To"] = "Recipient <john@example.com>"
    message["Subject"] = subject
    message["Date"] = "Fri, 05 Dec 2026 10:00:00 +0300"
    message["Message-ID"] = "<mcp-test@example.com>"
    message.set_content(body)
    return message.as_bytes()


def make_service(messages=None):
    settings = SimpleNamespace(max_message_bytes=2_000_000)
    service = IMAPService(settings)
    client = FakeIMAP(messages or {"1": make_message()})
    service.connection = lambda: nullcontext(client)
    return service, client


def test_imap_text_accepts_bytes_and_strings():
    assert IMAPService._imap_text(b"UIDPLUS") == "UIDPLUS"
    assert IMAPService._imap_text("UIDPLUS") == "UIDPLUS"


def test_capabilities_accept_bytes_and_strings():
    client = SimpleNamespace(capabilities=(b"IMAP4REV1", "UIDPLUS", b"MOVE"))
    assert IMAPService._capabilities(client) == {"IMAP4REV1", "UIDPLUS", "MOVE"}


def test_folder_and_flags_parsing_accept_strings():
    folder = r'(\HasNoChildren \Trash) "." Trash'
    assert IMAPService._decode_folder(folder)["name"] == "Trash"
    assert IMAPService._decode_folder(folder.encode())["flags"] == [
        r"\HasNoChildren", r"\Trash"
    ]
    assert IMAPService._flags(r"UID 1 FLAGS (\Seen \Flagged)") == [
        r"\Seen", r"\Flagged"
    ]


def test_fetch_and_search_results_accept_strings():
    metadata, raw = IMAPService._fetch_bytes([("UID 1 FLAGS (\\Seen)", "hello")])
    assert metadata == b"UID 1 FLAGS (\\Seen)"
    assert raw == b"hello"
    assert IMAPService._search_uids(["1 2 3"]) == ["1", "2", "3"]
    assert IMAPService._search_uids([b"4 5"]) == ["4", "5"]


def test_local_search_fallback_matches_subject_when_server_search_misses():
    service, client = make_service({"1": make_message("An unrelated subject") ,
                                    "2": make_message("A searchable subject")})
    assert service._fallback_search_uids(
        client,
        sender="",
        recipient="",
        subject="searchable subject",
        query="",
        since="",
        before="",
        unread_only=False,
        read_only=False,
        flagged_only=False,
        message_id="",
        has_attachments=None,
        scan_limit=50,
    ) == ["2"]


def test_copy_returns_destination_uid_not_source_uid():
    service, _ = make_service({"17": make_message()})
    result = service.copy_email("INBOX", "17", "Archive")
    assert result["source_uid"] == "17"
    assert result["destination_uid"] == "42"
    assert result["uid"] == "42"
