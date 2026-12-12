"""Parse `email:password:totp_secret` and generate the current TOTP code."""
import base64
import hashlib
import hmac
import struct
import time
from typing import Dict, Optional

def parse_account_line(raw: str) -> Optional[Dict[str, str]]:
    text = (raw or "").strip()
    if text.lower().startswith("/glogin"):
        text = text.split(None, 1)[-1].strip()
    parts = text.split(":")
    if len(parts) < 3:
        return None
    email, password, secret = parts[0].strip(), parts[1], ":".join(parts[2:]).strip()
    if "@" not in email or not password or not secret:
        return None
    return {"email": email, "password": password, "totp_secret": _clean_secret(secret)}


def _clean_secret(secret: str) -> str:
    return "".join(ch for ch in secret.upper() if ch.isalnum())


def totp_code(secret: str, step: int = 30, digits: int = 6) -> str:
    """Return the current 6-digit TOTP code for a base32 secret."""
    key = _b32decode(_clean_secret(secret))
    counter = int(time.time()) // step
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10 ** digits)).zfill(digits)


def _b32decode(secret: str) -> bytes:
    padded = secret + "=" * ((8 - len(secret) % 8) % 8)
    return base64.b32decode(padded, casefold=True)
