"""Verify mailbox authentication without sending or changing any message."""

from __future__ import annotations

import smtplib
import ssl
import sys

from roundcube_mcp.config import Settings
from roundcube_mcp.imap_service import IMAPService


def main() -> int:
    settings = Settings.from_env()
    try:
        settings.validate_mailbox()
        imap = IMAPService(settings)
        folders = imap.list_folders()
        print(f"IMAP authentication succeeded. Discovered {len(folders)} folders.")
        for folder in folders:
            print(f" - {folder['name']} ({', '.join(folder['flags'])})")

        if settings.smtp_security == "ssl":
            smtp_context = smtplib.SMTP_SSL(
                settings.smtp_host,
                settings.smtp_port,
                timeout=settings.smtp_timeout,
                context=ssl.create_default_context(),
            )
        else:
            smtp_context = smtplib.SMTP(
                settings.smtp_host,
                settings.smtp_port,
                timeout=settings.smtp_timeout,
            )

        with smtp_context as smtp:
            smtp.ehlo()
            if settings.smtp_security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            smtp.login(settings.mail_username, settings.mail_password)
            print("SMTP authentication succeeded. No email was sent.")

        return 0
    except Exception as exc:
        print(f"Connection check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
