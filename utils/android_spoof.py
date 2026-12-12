"""Apply SpoofingCollection device profiles to the Android (redroid) container.

Profiles live in the `spoofing/` git submodule (https://github.com/andreidevs/SpoofingCollection,
`devices.json`). Redroid has no Magisk/LSPosed, so the identity props from a profile are
applied at runtime with `adb shell setprop` (the container is rooted/userdebug). Props are
in-memory: they reset when the container restarts, re-run /spoof to re-apply.
"""
import io
import json
import logging
import os
import re
import subprocess
import time
import urllib.request
import zipfile
from typing import Dict, List, Optional, Tuple

from utils.android_google_login import _adb, ensure_adb_connected

logger = logging.getLogger(__name__)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEVICES_JSON = os.path.join(_ROOT, "spoofing", "devices.json")
SNAPSHOT_PATH = os.path.join(_ROOT, "tmp", "spoof-snapshot.json")
RESETPROP_REMOTE = "/data/local/tmp/resetprop"
MAGISK_APK_URL = "https://github.com/topjohnwu/Magisk/releases/download/v28.1/Magisk-v28.1.apk"

# Props shown in /spoof status output.
IDENTITY_PROPS = (
    "ro.product.model",
    "ro.product.manufacturer",
    "ro.product.brand",
    "ro.product.device",
    "ro.product.name",
    "ro.build.fingerprint",
    "ro.build.version.release",
    "ro.build.version.security_patch",
)

_PROPS_LINE = re.compile(r"^\[([^\]]+)\]: \[(.*)\]$")
_PROFILES_CACHE: Optional[Dict[str, dict]] = None


def devices_json_path() -> str:
    return DEVICES_JSON


def load_profiles(force: bool = False) -> Dict[str, dict]:
    """Read spoofing/devices.json (cached). Raises RuntimeError when missing."""
    global _PROFILES_CACHE
    if _PROFILES_CACHE is not None and not force:
        return _PROFILES_CACHE
    if not os.path.isfile(DEVICES_JSON):
        raise RuntimeError(
            "spoofing/devices.json not found - initialize the submodule: "
            "git submodule update --init spoofing"
        )
    with open(DEVICES_JSON, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not data:
        raise RuntimeError("spoofing/devices.json is empty or malformed")
    _PROFILES_CACHE = data
    return data


def list_profiles() -> List[Tuple[str, str]]:
    """Return [(profile_name, title), ...] sorted by name."""
    return sorted(
        (name, info.get("title", name)) for name, info in load_profiles().items()
    )


def resolve_profile(name: str) -> Optional[str]:
    """Map a user-supplied name to a profile key (case-insensitive, prefix/suffix tolerant)."""
    profiles = load_profiles()
    n = (name or "").strip()
    if not n:
        return None
    if n in profiles:
        return n
    lower = {k.lower(): k for k in profiles}
    ln = n.lower()
    if ln in lower:
        return lower[ln]
    if (ln + "-spoofer") in lower:
        return lower[ln + "-spoofer"]
    matches = [
        k
        for k in profiles
        if ln in k.lower() or ln in str(profiles[k].get("title", "")).lower()
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def props_for_profile(profile: str) -> Dict[str, str]:
    """The props a profile applies. devices.json carries no ro.build.version.release/sdk,
    so the whole dict is safe to set on a running container."""
    info = load_profiles().get(profile)
    if not info:
        raise RuntimeError(f"unknown profile: {profile}")
    props = info.get("props") or {}
    return {str(k): str(v) for k, v in props.items() if str(v) != ""}


def _get_props(serial: str) -> Dict[str, str]:
    """One `getprop` call, parsed into {key: value}."""
    r = _adb("-s", serial, "shell", "getprop", timeout=30)
    props: Dict[str, str] = {}
    for line in (r.stdout or "").splitlines():
        m = _PROPS_LINE.match(line.strip())
        if m:
            props[m.group(1)] = m.group(2)
    return props


def _ensure_root(serial: str, timeout: int = 30) -> bool:
    """`adb root`, then wait until the shell reports uid=0."""
    try:
        _adb("-s", serial, "root", timeout=15)
    except Exception as exc:
        logger.warning("adb root failed: %s", exc)
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1)
        serial_now = ensure_adb_connected(target=serial) or serial
        if serial_now != serial:
            serial = serial_now
        try:
            r = _adb("-s", serial, "shell", "id -u", timeout=10)
            if (r.stdout or "").strip() == "0":
                return True
        except Exception:
            pass
    return False


def _download_resetprop_binary(abi: str) -> str:
    """Download and cache Magisk's multi-call binary (works as resetprop) for `abi`."""
    safe_abi = re.sub(r"[^a-zA-Z0-9_-]", "", abi or "x86_64") or "x86_64"
    cache_path = os.path.join(os.path.dirname(SNAPSHOT_PATH), f"resetprop-{safe_abi}")
    if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 50_000:
        return cache_path
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    req = urllib.request.Request(MAGISK_APK_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        apk_bytes = resp.read()
    with zipfile.ZipFile(io.BytesIO(apk_bytes)) as zf:
        candidates = [
            f"lib/{safe_abi}/libmagisk.so",
            f"lib/{safe_abi}/libmagisk64.so",
            f"lib/{safe_abi}/libmagisk32.so",
        ]
        member = next((c for c in candidates if c in zf.namelist()), None)
        if not member:
            raise RuntimeError(f"resetprop binary for ABI {safe_abi} not found in Magisk APK")
        bin_data = zf.read(member)
    tmp_path = cache_path + ".tmp"
    with open(tmp_path, "wb") as fh:
        fh.write(bin_data)
    os.replace(tmp_path, cache_path)
    return cache_path


def _ensure_resetprop(serial: str) -> Optional[str]:
    """Ensure Magisk's resetprop is available on the device (needed for `ro.*` props)."""
    try:
        chk = _adb(
            "-s", serial, "shell",
            f"[ -x {RESETPROP_REMOTE} ] && echo {RESETPROP_REMOTE} || command -v resetprop 2>/dev/null || true",
            timeout=15,
        )
        found = (chk.stdout or "").strip().splitlines()
        if found and found[0].strip():
            return found[0].strip()
    except Exception as exc:
        logger.warning("resetprop check failed: %s", exc)

    try:
        abi_res = _adb("-s", serial, "shell", "getprop ro.product.cpu.abi", timeout=15)
        abi = (abi_res.stdout or "").strip() or "x86_64"
        local_bin = _download_resetprop_binary(abi)
        push = _adb("-s", serial, "push", local_bin, RESETPROP_REMOTE, timeout=60)
        if push.returncode != 0:
            logger.warning("resetprop push failed: %s", (push.stderr or push.stdout or "").strip())
            return None
        _adb("-s", serial, "shell", f"chmod 755 {RESETPROP_REMOTE}", timeout=15)
        return RESETPROP_REMOTE
    except Exception as exc:
        logger.warning("Failed to provision resetprop (falling back to setprop): %s", exc)
        return None


def _set_props(serial: str, props: Dict[str, str]) -> Tuple[bool, str]:
    """Apply props with resetprop (can overwrite `ro.*`), falling back to setprop."""
    if not props:
        return True, ""
    tool = _ensure_resetprop(serial) or "setprop"
    cmds = []
    for k, v in props.items():
        if v == "" and tool != "setprop":
            cmds.append("%s --delete %s" % (tool, k))
        else:
            cmds.append("%s %s '%s'" % (tool, k, v.replace("'", "'\\''")))
    script = "; ".join(cmds)
    r = _adb("-s", serial, "shell", script, timeout=120)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode == 0 and not out, out[:200]


def _read_snapshot() -> Optional[dict]:
    try:
        with open(SNAPSHOT_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_snapshot(snapshot: dict) -> None:
    os.makedirs(os.path.dirname(SNAPSHOT_PATH), exist_ok=True)
    with open(SNAPSHOT_PATH, "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, ensure_ascii=False, indent=1)


def status(target: Optional[str] = None) -> dict:
    """Current device identity + applied-profile snapshot (no changes)."""
    result: dict = {"connected": False, "snapshot": _read_snapshot()}
    serial = ensure_adb_connected(target=target)
    if not serial:
        return result
    result["connected"] = True
    result["serial"] = serial
    try:
        props = _get_props(serial)
    except Exception as exc:
        result["error"] = str(exc)
        return result
    result["props"] = {k: props.get(k, "") for k in IDENTITY_PROPS}
    return result


def apply_profile(profile: str, target: Optional[str] = None) -> dict:
    """Apply a device profile to the running container via ADB setprop.

    Saves the pre-spoof values once (tmp/spoof-snapshot.json) so /spoof off can
    restore them. Returns a result dict; raises RuntimeError on hard failures.
    """
    props = props_for_profile(profile)
    serial = ensure_adb_connected(target=target)
    if not serial:
        raise RuntimeError("no Android device connected (check ANDROID_ADB_HOST)")
    if not _ensure_root(serial):
        raise RuntimeError("adb root failed - is the container rooted?")
    serial = ensure_adb_connected(target=serial) or serial

    before = _get_props(serial)
    snapshot = _read_snapshot()
    if not snapshot:
        _write_snapshot(
            {
                "profile": profile,
                "saved_at": int(time.time()),
                "props": {k: before.get(k, "") for k in props},
            }
        )

    ok, err = _set_props(serial, props)
    after = _get_props(serial)
    mismatched = [k for k, v in props.items() if after.get(k, "") != v]
    result = {
        "profile": profile,
        "title": load_profiles()[profile].get("title", profile),
        "serial": serial,
        "applied": len(props) - len(mismatched),
        "total": len(props),
        "mismatched": mismatched,
        "error": err,
        "ok": ok and not mismatched,
    }
    logger.info(
        "Spoof profile %s: %s/%s props applied on %s",
        profile,
        result["applied"],
        result["total"],
        serial,
    )
    return result


def reset_profile(target: Optional[str] = None) -> dict:
    """Restore the props captured in the snapshot and delete it."""
    snapshot = _read_snapshot()
    if not snapshot:
        return {"ok": True, "restored": 0, "note": "no spoof snapshot - nothing to reset"}
    serial = ensure_adb_connected(target=target)
    if not serial:
        raise RuntimeError("no Android device connected (check ANDROID_ADB_HOST)")
    if not _ensure_root(serial):
        raise RuntimeError("adb root failed - is the container rooted?")
    serial = ensure_adb_connected(target=serial) or serial

    saved = snapshot.get("props") or {}
    ok, err = _set_props(serial, {k: str(v) for k, v in saved.items()})
    try:
        os.remove(SNAPSHOT_PATH)
    except OSError:
        pass
    return {
        "ok": ok,
        "restored": len(saved),
        "profile": snapshot.get("profile", "?"),
        "error": err,
    }


def current_profile() -> Optional[str]:
    snapshot = _read_snapshot()
    return snapshot.get("profile") if snapshot else None


def apply_from_env() -> Optional[str]:
    """Auto-apply the profile named by SPOOF_DEVICE (used at bot startup).

    No-op when the env var is unset or the profile is already active.
    Returns a short status string, or None when nothing was done.
    """
    name = (os.environ.get("SPOOF_DEVICE") or "").strip()
    if not name:
        return None
    profile = resolve_profile(name)
    if not profile:
        return f"SPOOF_DEVICE={name}: unknown profile (see /spoof)"
    if current_profile() == profile:
        st = status()
        model = (st.get("props") or {}).get("ro.product.model", "")
        expected = props_for_profile(profile).get("ro.product.model", "")
        if model == expected:
            return None
    result = apply_profile(profile)
    if result["ok"]:
        return f"auto-spoof {profile} ({result['title']}): {result['applied']} props"
    return (
        f"auto-spoof {profile}: partial "
        f"({result['applied']}/{result['total']}, mismatched={result['mismatched'][:3]})"
    )