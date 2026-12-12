"""Sticky proxy sessions shared between the user's browser and the bot.

`/createsession` builds one Decodo/Bright Data session and returns the proxy
URL. Later `/verify` reuses that same session id so both sides exit from the
same IP.
"""
import logging
import os
import re
import time
import uuid
from typing import Dict, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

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


def _decodo_state_name(state: str) -> str:
    """Преобразовать 2-буквенный код штата США в формат Decodo (us_<state_name>)."""
    code = (state or "").strip().lower()[:2]
    if not code:
        return ""
    from utils.sheerid_base import BaseSheerIDVerifier

    return BaseSheerIDVerifier.DECODO_US_STATE_NAMES.get(code, "")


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
    zone = ""
    if "-zone-" in username:
        zone = username.split("-zone-", 1)[1].split("-", 1)[0].lower()
    isp_like = any(k in zone for k in ("isp", "dc", "datacenter", "static"))
    if state and not isp_like:
        username = f"{username}-state-{state}"
    auth = f"{username}:{password}" if password else username
    return f"{scheme}://{auth}@{host}"


def _decodo(base: str, session_id: str, state: str) -> str:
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
    decodo_state = _decodo_state_name(state)
    if decodo_state:
        if "-state-" in username:
            username = re.sub(r"-state-[A-Za-z0-9_]+", f"-state-{decodo_state}", username)
        else:
            username = f"{username}-state-{decodo_state}"
    elif "-state-" in username:
        # Убираем штат из базового URL, если пользователь запросил сессию без штата.
        username = re.sub(r"-state-[A-Za-z0-9_]+", "", username)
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


def create_clean_session(
    user_id: int, state: str = "", max_attempts: int = 5
) -> Tuple[Dict, Optional[Dict], str]:
    """Создать sticky-сессию, предварительно подобрав чистый домашний US IP (без бизнес/хостинг ASN)."""
    from utils.sheerid_base import BaseSheerIDVerifier

    state = (state or "").strip().lower()[:2]
    if not _base_proxy():
        return create_session(user_id, state), None, "Proxy is not configured"

    # Временный экземпляр нужен только для единой политики проверки org/country.
    checker = BaseSheerIDVerifier(verification_id="0" * 24)
    checker.target_state = state
    last_record: Optional[Dict] = None
    last_info: Optional[Dict] = None
    last_note = ""

    attempts = max(1, int(max_attempts))
    for attempt in range(attempts):
        session_id = uuid.uuid4().hex
        proxy = build_proxy(session_id, state)
        record = {
            "session_id": session_id,
            "state": state,
            "proxy": proxy,
            "created_at": time.time(),
        }
        last_record = record
        try:
            with httpx.Client(proxy=proxy, timeout=15.0) as client:
                resp = client.get("https://ipinfo.io/json")
                resp.raise_for_status()
                info = resp.json()
        except Exception as exc:
            last_note = f"IP check failed: {exc}"
            logger.warning(
                "createsession IP check failed (attempt %d/%d): %s",
                attempt + 1,
                attempts,
                exc,
            )
            continue

        if not isinstance(info, dict):
            last_note = "IP check returned invalid JSON"
            continue

        last_info = info
        rejection = checker._check_ipinfo_policy(info)
        if rejection is None:
            _SESSIONS[int(user_id)] = record
            return record, info, ""
        last_note = f"IP rejected ({rejection})"
        logger.info(
            "createsession IP rejected (attempt %d/%d: %s); rotating session",
            attempt + 1,
            attempts,
            rejection,
        )

    assert last_record is not None
    _SESSIONS[int(user_id)] = last_record
    return last_record, last_info, last_note


def get_session(user_id: int) -> Optional[Dict]:
    record = _SESSIONS.get(int(user_id))
    if not record:
        return None
    if time.time() - float(record.get("created_at") or 0) > SESSION_TTL:
        _SESSIONS.pop(int(user_id), None)
        return None
    return record


def apply_to_verifier(verifier, user_id: int) -> Optional[Dict]:
    """Привязать активную sticky-сессию пользователя к verifier до запуска браузера."""
    from utils import sheerid_browser

    sticky = get_session(user_id)
    if not sticky:
        return None
    # Снимаем блокировку на время установки штата сессии, чтобы set_target_state применился.
    verifier.lock_session = False
    verifier.session_id = sticky["session_id"]
    proxy_state = (sticky.get("state") or "").strip().lower()[:2]
    detected_state = (sticky.get("detected_state") or "").strip().lower()[:2]
    geo_state = proxy_state or detected_state

    if proxy_state:
        verifier.set_target_state(proxy_state)
    else:
        # Не добавляем -state- к URL прокси, чтобы Decodo остался на том же проверенном IP.
        verifier.target_state = ""
        verifier.timezone = (
            sheerid_browser.timezone_for_state(geo_state) if geo_state else None
        )
        if hasattr(verifier, "_apply_session_proxy"):
            verifier._apply_session_proxy()

    if geo_state:
        _lock_school(verifier, geo_state)

    verifier.lock_session = True
    logger.info(
        "Using sticky proxy session %s (proxy_state=%s geo_state=%s) for user %s",
        sticky["session_id"][:8],
        proxy_state or "any",
        geo_state or "any",
        user_id,
    )
    return sticky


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


REGION_TO_STATE = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct", "delaware": "de",
    "florida": "fl", "georgia": "ga", "hawaii": "hi", "idaho": "id",
    "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks",
    "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn",
    "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne",
    "nevada": "nv", "new hampshire": "nh", "new jersey": "nj",
    "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or",
    "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
    "district of columbia": "dc",
}


def state_from_region(region: str) -> str:
    key = (region or "").strip().lower()
    if key in REGION_TO_STATE:
        return REGION_TO_STATE[key]
    if len(key) == 2 and key.isalpha():
        return key
    return ""


def remember_state(user_id: int, state: str) -> Optional[Dict]:
    """Сохранить фактический штат выходного IP для подбора вуза и таймзоны без пересборки URL прокси."""
    record = _SESSIONS.get(int(user_id))
    if not record:
        return None
    state = (state or "").strip().lower()[:2]
    if not state:
        return record
    record["detected_state"] = state
    return record


def _lock_school(verifier, state: str) -> None:
    """Pick a platform school in the sticky state so geo matches the proxy."""
    import importlib
    import random

    try:
        mod = importlib.import_module(verifier.__class__.__module__.rsplit(".", 1)[0] + ".config")
        schools = getattr(mod, "SCHOOLS", {}) or {}
    except Exception:
        return
    matches = [
        sid for sid, school in schools.items()
        if (school.get("state") or "").lower() == state
    ]
    if not matches:
        return
    chosen = random.choice(matches)
    verifier._early_school_id = chosen
    logger.info("Sticky geo locked school %s for state %s", chosen, state.upper())


def remember_account(user_id: int, account: dict) -> None:
    record = _SESSIONS.setdefault(int(user_id), {})
    record["account"] = {
        "email": account.get("email") or "",
        "password": account.get("password") or "",
        "totp_secret": account.get("totp_secret") or "",
    }


def get_account(user_id: int):
    record = _SESSIONS.get(int(user_id)) or {}
    return record.get("account")
