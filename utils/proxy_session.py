"""Sticky proxy sessions shared between the user's browser and the bot.

`/createsession` builds one Decodo/Bright Data session and returns the proxy
URL. Later `/verify` reuses that same session id so both sides exit from the
same IP.
"""
import os
import time
import uuid
from typing import Dict, Optional

# user_id -> session dict
_SESSIONS: Dict[int, Dict] = {}
# Decodo sticky window used by the bot.
SESSION_TTL = 10 * 60


def _base_proxy() -> str:
    proxy = (os.getenv("SHEERID_PROXY") or "").strip()
    if proxy:
        return proxy
    try:
        import config as _config

        return (getattr(_config, "SHEERID_PROXY", "") or "").strip()
    except Exception:
        return ""


def build_proxy(session_id: str, state: str = "") -> str:
    """Return a sticky proxy URL for the given session id and optional US state."""
    base = _base_proxy()
    if not base or not session_id:
        return ""
    state = (state or "").strip().lower()[:2]
    if "brd.superproxy.io" in base or "brd-customer" in base:
        return _bright_data(base, session_id, state)
    if "gate.decodo.com" in base:
        return _decodo(base, session_id, state)
    # Unknown provider: return the base URL unchanged.
    return base


def _split(base: str):
    if "://" in base:
        scheme, rest = base.split("://", 1)
    else:
        scheme, rest = "http", base
    if "@" not in rest:
        return scheme, "", "", rest
    auth, host = rest.rsplit("@", 1)
    if ":" in auth:
        username, password = auth.split(":", 1)
    else:
        username, password = auth, ""
    return scheme, username, password, host


def _bright_data(base: str, session_id: str, state: str) -> str:
    scheme, username, password, host = _split(base)
    for suffix in ("-session-", "-country-", "-state-"):
        idx = username.find(suffix)
        if idx != -1:
            username = username[:idx]
    username = f"{username}-session-{session_id}-country-us"
    if state:
        username = f"{username}-state-{state}"
    auth = f"{username}:{password}" if password else username
    return f"{scheme}://{auth}@{host}"


def _decodo(base: str, session_id: str, state: str) -> str:
    import re

    scheme, username, password, host = _split(base)
    token = session_id[:16]
    if not username.startswith("user-"):
        username = f"user-{username}"
    if "-country-" not in username:
        username = f"{username}-country-us"
    if "-session-" in username:
        username = re.sub(r"-session-[A-Za-z0-9_]+", f"-session-{token}", username)
    else:
        username = f"{username}-session-{token}"
    if "-sessionduration-" not in username:
        username = f"{username}-sessionduration-10"
    if state and "-state-" not in username:
        username = f"{username}-state-{state}"
    auth = f"{username}:{password}" if password else username
    return f"{scheme}://{auth}@{host}"


def create_session(user_id: int, state: str = "") -> Dict:
    """Create and store a sticky session for a Telegram user."""
    session_id = uuid.uuid4().hex
    state = (state or "").strip().lower()[:2]
    proxy = build_proxy(session_id, state)
    record = {
        "session_id": session_id,
        "state": state,
        "proxy": proxy,
        "created_at": time.time(),
    }
    _SESSIONS[int(user_id)] = record
    return record


def get_session(user_id: int) -> Optional[Dict]:
    record = _SESSIONS.get(int(user_id))
    if not record:
        return None
    if time.time() - float(record.get("created_at") or 0) > SESSION_TTL:
        _SESSIONS.pop(int(user_id), None)
        return None
    return record


def clear_session(user_id: int) -> None:
    _SESSIONS.pop(int(user_id), None)


def proxy_parts(proxy_url: str) -> Dict[str, str]:
    """Split a proxy URL into fields a browser extension can paste."""
    scheme, username, password, host = _split(proxy_url)
    hostname, port = host, ""
    if ":" in host:
        hostname, port = host.rsplit(":", 1)
    return {
        "scheme": scheme,
        "host": hostname,
        "port": port,
        "username": username,
        "password": password,
        "url": proxy_url,
    }
