from email import policy
from email.parser import BytesParser

import pytest

from roundcube_mcp.email_utils import (
    build_message,
    clean_header,
    imap_quote,
    parse_message,
    safe_filename,
    validate_email_address,
)


def test_validate_email_address_accepts_valid_address():
    assert validate_email_address("John <john@example.com>") == "john@example.com"


@pytest.mark.parametrize("value", ["no-at-symbol", "bad@", "@example.com", "a b@example.com"])
def test_validate_email_address_rejects_invalid_address(value):
    with pytest.raises(ValueError):
        validate_email_address(value)


def test_clean_header_rejects_newline_injection():
    with pytest.raises(ValueError):
        clean_header("hello\r\nBcc: attacker@example.com", "Subject")


def test_imap_quote_escapes_quotes_and_backslashes():
    assert imap_quote('a"b\\c') == '"a\\"b\\\\c"'


def test_safe_filename_removes_path_components():
    assert safe_filename("../../secret.txt") == "secret.txt"
    assert safe_filename("folder\\secret.txt") == "secret.txt"


def test_build_and_parse_multipart_message_with_attachment():
    message = build_message(
        from_address="sender@example.com",
        from_name="Oraforge",
        to=["recipient@example.com"],
        cc=None,
        bcc=None,
        reply_to=None,
        subject="A test",
        text_body="Hello from text",
        html_body="<p>Hello from HTML</p>",
        attachments=[{
            "filename": "hello.txt",
            "content_type": "text/plain",
            "content_base64": "d29ybGQ=",
        }],
        max_attachment_bytes=1024,
    )

    parsed = parse_message(message.as_bytes(policy=policy.SMTP))
    assert parsed["headers"]["subject"] == "A test"
    assert parsed["headers"]["from"][0]["email"] == "sender@example.com"
    assert "Hello from text" in parsed["text_body"]
    assert "Hello from HTML" in parsed["html_body"]
    assert len(parsed["attachments"]) == 1
    assert parsed["attachments"][0]["filename"] == "hello.txt"
