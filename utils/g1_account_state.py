"""Persistent per-account state ledger for Google One promo / stack runs.

Tracks which Google accounts have already activated a 1-per-account EFT promo
(stored in `tmp/g1promo-accounts.json`) so repeated /g1promo runs do not waste
an attempt unless explicitly overridden with `--force`.
"""
import json
import os
import threading
import time
from typing import Dict, Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(_ROOT, "tmp", "g1promo-accounts.json")

_LOCK = threading.Lock()


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def load_state() -> Dict[str, dict]:
    """Read the account ledger JSON from disk (empty dict when absent/corrupt)."""
    with _LOCK:
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def _save_state_unlocked(state: Dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp_path = STATE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
    os.replace(tmp_path, STATE_PATH)


def get_account_state(email: str) -> Optional[dict]:
    """Return the stored record for an account, or None."""
    key = _normalize_email(email)
    if not key:
        return None
    rec = load_state().get(key)
    return dict(rec) if isinstance(rec, dict) else None


def is_promo_used(email: str) -> Optional[dict]:
    """Return the record if this account already activated a promo, else None."""
    rec = get_account_state(email)
    if not rec:
        return None
    if rec.get("used") or rec.get("status") == "subscribed":
        return rec
    return None


def record_account_result(
    email: str,
    result: dict,
    *,
    profile: Optional[str] = None,
    mode: str = "promo",
) -> Optional[dict]:
    """Record a promo/stack execution outcome for an account.

    Dry scans update `last_dry_scan` without overwriting an existing `used=True`
    status or incrementing live attempt counters.
    """
    key = _normalize_email(email)
    if not key or not isinstance(result, dict):
        return None

    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status = str(result.get("status") or "error")

    with _LOCK:
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as fh:
                state = json.load(fh)
            if not isinstance(state, dict):
                state = {}
        except (OSError, ValueError):
            state = {}

        prev = state.get(key) if isinstance(state.get(key), dict) else {}
        rec = dict(prev)
        rec["email"] = key
        rec["mode"] = mode
        rec["updated_at"] = now
        if profile:
            rec["profile"] = profile
        if result.get("family"):
            rec["family"] = result["family"]

        if status == "dry_scan":
            rec["last_dry_scan"] = {
                "at": now,
                "family": result.get("family"),
                "zero_offers": result.get("zero_offers", 0),
                "sku": result.get("sku"),
                "offer_id": result.get("offer_id"),
                "period": result.get("period"),
            }
            if "status" not in rec:
                rec["status"] = "dry_scan"
        else:
            rec["attempts"] = int(rec.get("attempts") or 0) + 1
            rec["last_status"] = status
            if status == "subscribed":
                rec["used"] = True
                rec["status"] = "subscribed"
                rec["subscribed_at"] = now
                rec["sku"] = result.get("sku")
                rec["offer_id"] = result.get("offer_id")
                rec["period"] = result.get("period")
                rec["expiry_before"] = result.get("expiry_before")
                rec["expiry_after"] = result.get("expiry_after")
            elif not rec.get("used"):
                rec["used"] = False
                rec["status"] = status
                if result.get("expiry_before"):
                    rec["expiry_before"] = result.get("expiry_before")

        state[key] = rec
        _save_state_unlocked(state)
        return dict(rec)


def format_used_warning(record: dict) -> str:
    """Human-readable warning shown when blocking a duplicate promo attempt."""
    sku = record.get("sku") or "?"
    offer = record.get("offer_id") or "?"
    exp = record.get("expiry_after") or "?"
    when = record.get("subscribed_at") or record.get("updated_at") or "?"
    return (
        f"⚠️ Account {record.get('email', '?')} already activated a promo.\n"
        f"Offer: {sku} / {offer}\n"
        f"Expiry: {exp} (recorded {when})\n\n"
        "Pass --force to run again, or --dry to scan without purchasing."
    )
