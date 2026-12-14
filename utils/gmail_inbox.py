"""Use the account's own Gmail address as the SheerID inbox via IMAP.

The disposable mail.tm domains carry poor reputation with SheerID's fraud
rules; the account's real gmail.com address is far stronger. Google requires
an application-specific password for IMAP, so the password is read from
GMAIL_APP_PASSWORD or, when that is unset, from GMAIL_APP_PASSWORD_FILE
(default /app/gmail_app_password.txt, generated once through the browser).
"""
import os

GMAIL_DOMAINS = ("gmail.com", "googlemail.com")
DEFAULT_PASSWORD_FILE = "/app/gmail_app_password.txt"


def app_password_for(email: str) -> str:
    """Return the Gmail app password for ``email``, or "" when unavailable."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return ""
    domain = email.rsplit("@", 1)[1]
    if domain not in GMAIL_DOMAINS:
        return ""
    password = (os.getenv("GMAIL_APP_PASSWORD") or "").strip()
    if password:
        return password
    path = (os.getenv("GMAIL_APP_PASSWORD_FILE") or DEFAULT_PASSWORD_FILE).strip()
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def configure_gmail_inbox(account: dict) -> bool:
    """Point the verifier at the account's Gmail inbox when possible.

    Returns True when the IMAP inbox is configured for this run; the caller
    keeps the disposable-inbox default otherwise.
    """
    email = str(account.get("email") or "").strip().lower()
    password = app_password_for(email)
    if not password:
        return False
    os.environ["TEMP_EMAIL_PROVIDER"] = "imap"
    os.environ.setdefault("SHEERID_EMAIL_MODE", "inbox")
    os.environ.setdefault("TEMP_EMAIL_IMAP_FALLBACK", "1")
    os.environ["IMAP_USER"] = email
    os.environ["IMAP_PASSWORD"] = password
    os.environ.setdefault("IMAP_ADDRESS_MODE", "base")
    return True