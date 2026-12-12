"""Google account login on Android emulator via uiautomator.

Adapted from https://github.com/aristeia/GoogleAccountSignInScript
"""
import logging
import os
import subprocess
import time
from typing import List, Optional

logger = logging.getLogger(__name__)

DEFAULT_ADB_TARGET = os.environ.get("ANDROID_ADB_HOST", "android:5555").strip()

try:
    from uiautomator import Device, JsonRPCError
except ImportError:
    Device = None
    JsonRPCError = Exception


def _adb(*args, timeout=30):
    return subprocess.run(["adb"] + list(args), capture_output=True, text=True, timeout=timeout)


def _list_online_devices() -> List[str]:
    """Возвращает список serial подключённых ADB-устройств в состоянии device."""
    r = _adb("devices", timeout=15)
    devices: List[str] = []
    for line in (r.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            devices.append(parts[0])
    return devices


def ensure_adb_connected(target: Optional[str] = None, timeout: int = 15) -> Optional[str]:
    """Запускает ADB-сервер и подключается к целевому эмулятору, если устройств нет."""
    adb_target = (target or os.environ.get("ANDROID_ADB_HOST") or DEFAULT_ADB_TARGET or "").strip()
    try:
        _adb("start-server", timeout=timeout)
    except Exception as exc:
        logger.warning("Не удалось запустить adb start-server: %s", exc)

    devices = _list_online_devices()
    if adb_target and adb_target in devices:
        return adb_target
    if devices:
        return devices[0]

    if adb_target:
        try:
            r = _adb("connect", adb_target, timeout=timeout)
            logger.info("ADB connect %s -> %s", adb_target, (r.stdout or r.stderr or "").strip())
        except Exception as exc:
            logger.warning("Ошибка adb connect %s: %s", adb_target, exc)
        devices = _list_online_devices()
        if adb_target in devices:
            return adb_target
        if devices:
            return devices[0]

    return None


def wait_for_boot(timeout=180, target: Optional[str] = None) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        serial = ensure_adb_connected(target=target)
        if serial:
            r = _adb("-s", serial, "shell", "getprop", "sys.boot_completed")
            if r.stdout.strip() == "1":
                return True
        time.sleep(3)
    return False


def _disable_play_protect(serial: Optional[str]) -> None:
    """Отключает Play Protect проверку для ADB-установок (иначе uiautomator APK зависает на диалоге)."""
    if not serial:
        return
    try:
        _adb(
            "-s", serial, "shell",
            "settings put global package_verifier_enable 0; "
            "settings put global verifier_verify_adb_installs 0; "
            "settings put secure package_verifier_user_consent -1",
            timeout=15,
        )
    except Exception:
        pass


class AndroidGoogleLogin:
    def __init__(self, serial: Optional[str] = None):
        if Device is None:
            raise RuntimeError("uiautomator package not installed")
        self.serial = ensure_adb_connected(target=serial)
        _disable_play_protect(self.serial)
        self.d = Device(self.serial) if self.serial else Device()
        try:
            self.d.orientation = "n"
        except Exception:
            pass

    def _adb_device(self, *args, timeout=30):
        if self.serial:
            return _adb("-s", self.serial, *args, timeout=timeout)
        return _adb(*args, timeout=timeout)

    def _click_if_exists(self, **kwargs) -> bool:
        el = self.d(**kwargs)
        if el.exists:
            el.click.wait()
            return True
        return False

    def _dismiss_anr(self) -> bool:
        """Закрывает системные ANR-диалоги (например, 'Pixel Launcher isn't responding')."""
        closed = False
        for selector in (
            {"resourceId": "android:id/aerr_close"},
            {"resourceId": "android:id/aerr_wait"},
        ):
            try:
                if self._click_if_exists(**selector):
                    logger.info("Закрыт системный ANR-диалог (%s)", selector["resourceId"])
                    time.sleep(1)
                    closed = True
            except Exception:
                pass
        return closed

    def _has_google_account(self, email: str) -> bool:
        """Проверяет через dumpsys account, добавлен ли уже этот Google-аккаунт."""
        try:
            r = self._adb_device("shell", "dumpsys", "account", timeout=15)
            needle = f"name={email.strip().lower()}, type=com.google"
            return needle in (r.stdout or "").lower()
        except Exception:
            return False

    def _wait_edit_text(self, timeout: int = 35) -> bool:
        """Ждёт появления поля EditText, попутно закрывая системные ANR-диалоги."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._dismiss_anr()
            try:
                if self.d(className="android.widget.EditText").exists:
                    return True
            except Exception:
                pass
            time.sleep(1)
        return False

    def login(self, email: str, password: str, totp_secret: str = "") -> str:
        """Perform Google sign-in. Returns a short status string."""
        if not wait_for_boot(target=self.serial):
            return "emulator not ready"
        if not self.serial:
            self.serial = ensure_adb_connected()

        if self._has_google_account(email):
            return f"already logged in as {email}"

        # Разбудить экран и убрать системные ANR-диалоги перед стартом
        try:
            self.d.screen.on()
        except Exception:
            pass
        self._dismiss_anr()

        # Открыть экран добавления аккаунта
        self._adb_device("shell", "am", "start", "-a", "android.settings.ADD_ACCOUNT_SETTINGS")
        time.sleep(3)
        self._dismiss_anr()

        # Нажать Google (ждём до 10 с, пока прогрузятся настройки)
        google_tapped = False
        for _ in range(10):
            self._dismiss_anr()
            if self._click_if_exists(textMatches="(?i)google"):
                google_tapped = True
                break
            time.sleep(1)
        if not google_tapped:
            # Фолбэк: первый элемент списка
            self.d(className="android.widget.TextView", instance=0).click.wait()
        time.sleep(2)

        # Ввод email (ждём окончания 'Checking info...' до 35 с)
        if not self._wait_edit_text(timeout=35):
            return "email field did not appear (check noVNC :6080)"
        self.d(className="android.widget.EditText").set_text(email)
        time.sleep(1)
        if not (self._click_if_exists(textMatches=".*(?i)next.*") or
                self._click_if_exists(descriptionMatches=".*(?i)next.*")):
            self.d.press.enter()
        time.sleep(3)

        # Ввод пароля
        if not self._wait_edit_text(timeout=35):
            return "password field did not appear (check noVNC :6080 — account exists or captcha)"
        self.d(className="android.widget.EditText").set_text(password)
        time.sleep(1)
        if not (self._click_if_exists(textMatches=".*(?i)next.*") or
                self._click_if_exists(descriptionMatches=".*(?i)next.*")):
            self.d.press.enter()
        time.sleep(4)

        # Опциональный TOTP (если Google предложил offline Security code или выбор способа —
        # переключаемся на Google Authenticator)
        if totp_secret:
            try:
                from utils.account_line import totp_code
                # Если уже на экране выбора способа входа — сразу выбираем Authenticator
                if not (
                    self._click_if_exists(textMatches="(?i).*authenticator.*")
                    or self._click_if_exists(descriptionMatches="(?i).*authenticator.*")
                ):
                    is_offline_code = (
                        self.d(resourceId="ootp-pin").exists
                        or self.d(textMatches="(?i).*security code.*").exists
                        or self.d(textMatches="(?i).*get your android.*").exists
                    )
                    if is_offline_code and (
                        self._click_if_exists(textMatches="(?i).*try another way.*")
                        or self._click_if_exists(descriptionMatches="(?i).*try another way.*")
                    ):
                        time.sleep(3)
                        self._click_if_exists(textMatches="(?i).*authenticator.*") or self._click_if_exists(
                            descriptionMatches="(?i).*authenticator.*"
                        )
                        time.sleep(3)
                else:
                    time.sleep(3)

                if self._wait_edit_text(timeout=15):
                    code = totp_code(totp_secret)
                    self.d(className="android.widget.EditText").set_text(code)
                    time.sleep(1)
                    if not (self._click_if_exists(textMatches=".*(?i)next.*") or
                            self._click_if_exists(descriptionMatches=".*(?i)next.*")):
                        self.d.press.enter()
                    time.sleep(4)
            except Exception as exc:
                logger.info("TOTP skipped: %s", exc)

        # Закрыть стандартные экраны после входа (I agree → загрузка → MORE → ACCEPT)
        patterns = ("(?i)don't sync", "(?i)don't turn on", "(?i)i agree", "(?i)more", "(?i)accept", "(?i)skip")
        for _ in range(3):
            clicked_any = False
            for pattern in patterns:
                self._dismiss_anr()
                if self._click_if_exists(textMatches=pattern):
                    clicked_any = True
                    time.sleep(2)
            if self._has_google_account(email) and not clicked_any:
                break
            time.sleep(2)

        if self._has_google_account(email):
            return f"logged in as {email}"
        return "login sequence finished (check noVNC :6080 if captcha/2FA remains)"


def login_google(email: str, password: str, totp_secret: str = "") -> str:
    """Convenience wrapper used by the bot command."""
    try:
        bot = AndroidGoogleLogin()
        return bot.login(email, password, totp_secret)
    except Exception as exc:
        logger.exception("Android login failed")
        return f"error: {exc}"


def ensure_google_one(timeout=180) -> str:
    """Install Google One if missing. Prefers apks/google-one.apk."""
    serial = ensure_adb_connected()
    adb_prefix = ["-s", serial] if serial else []
    pkg = "com.google.android.apps.subscriptions.red"
    r = _adb(*adb_prefix, "shell", "pm", "path", pkg)
    if "package:" in (r.stdout or ""):
        return "Google One already installed"

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local_apk = os.path.join(here, "apks", "google-one.apk")
    if not os.path.isfile(local_apk):
        return "APK missing: put google-one.apk into apks/ folder"

    logger.info("Pushing Google One APK (%s bytes)", os.path.getsize(local_apk))
    push = _adb(*adb_prefix, "push", local_apk, "/data/local/tmp/google-one.apk", timeout=120)
    if push.returncode != 0:
        return "adb push failed: " + (push.stderr or push.stdout or "")[:200]

    inst = _adb(
        *adb_prefix, "shell", "pm", "install", "-r", "-d",
        "-i", "com.android.vending", "/data/local/tmp/google-one.apk",
        timeout=120,
    )
    time.sleep(2)
    r = _adb(*adb_prefix, "shell", "pm", "path", pkg)
    if "package:" in (r.stdout or ""):
        return "Google One installed OK"
    return "install failed: " + (inst.stdout or inst.stderr or "")[:300]


def skip_google_one_onboarding(max_steps: int = 12) -> str:
    """Запускает Google One и автоматически проходит экраны первичного онбординга."""
    if Device is None:
        return "onboarding skipped: uiautomator not installed"

    serial = ensure_adb_connected()
    adb_prefix = ["-s", serial] if serial else []
    pkg = "com.google.android.apps.subscriptions.red"

    # Запустить приложение, чтобы экраны онбординга реально появились на экране
    _adb(*adb_prefix, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1", timeout=20)
    time.sleep(4)

    d = Device(serial) if serial else Device()
    patterns = (
        "(?i)^get started$",
        "(?i)^continue$",
        "(?i)^next$",
        "(?i)^skip$",
        "(?i)^i agree$",
        "(?i)^accept$",
        "(?i)^got it$",
        "(?i)^ok$",
        "(?i)^not now$",
        "(?i)^no thanks$",
        "(?i)^later$",
        "(?i)^done$",
        "(?i)^while using the app$",
        "(?i)^allow$",
        "(?i)^dismiss$",
        "(?i)^close$",
    )
    resource_ids = (
        f"{pkg}:id/get_started_button",
        "android:id/aerr_close",
    )

    tapped = 0
    empty_rounds = 0
    for _ in range(max_steps):
        clicked = False
        for rid in resource_ids:
            try:
                el = d(resourceId=rid)
                if el.exists:
                    el.click.wait()
                    tapped += 1
                    clicked = True
                    time.sleep(2)
                    break
            except Exception:
                pass
        if clicked:
            empty_rounds = 0
            continue

        for pat in patterns:
            try:
                el = d(textMatches=pat)
                if not el.exists:
                    el = d(descriptionMatches=pat)
                if el.exists:
                    el.click.wait()
                    tapped += 1
                    clicked = True
                    time.sleep(2)
                    break
            except Exception:
                pass

        if clicked:
            empty_rounds = 0
        else:
            empty_rounds += 1
            if empty_rounds >= 2:
                break
            time.sleep(2)

    return f"onboarding taps: {tapped}"


def _tap_any(labels, d=None, retries: int = 1) -> bool:
    """Нажимает первую кнопку с точным регистронезависимым совпадением текста через uiautomator."""
    import re

    if Device is None:
        return False
    if d is None:
        serial = ensure_adb_connected()
        d = Device(serial) if serial else Device()

    for _ in range(retries):
        try:
            anr = d(resourceId="android:id/aerr_close")
            if anr.exists:
                anr.click.wait()
                time.sleep(1.0)
        except Exception:
            pass

        for lab in labels:
            pat = f"(?i)^{re.escape(lab)}$"
            try:
                el = d(textMatches=pat)
                if not el.exists:
                    el = d(descriptionMatches=pat)
                if el.exists:
                    el.click.wait()
                    time.sleep(1.5)
                    return True
            except Exception:
                pass
        time.sleep(0.8)
    return False


def ensure_play_store_account(max_steps: int = 6) -> str:
    """Открывает Play Store и подтверждает первичные экраны аккаунта."""
    serial = ensure_adb_connected()
    adb_prefix = ["-s", serial] if serial else []
    pkg = "com.android.vending"
    _adb(*adb_prefix, "shell", "am", "start", "-n", pkg + "/com.google.android.finsky.activities.MainActivity")
    time.sleep(4)
    d = Device(serial) if (Device is not None and serial) else (Device() if Device is not None else None)
    labels = ("Accept", "I agree", "Continue", "Next", "OK", "Got it", "Sign in", "Yes", "Agree")
    tapped = 0
    for _ in range(max_steps):
        if _tap_any(labels, d=d):
            tapped += 1
        else:
            break
    _adb(*adb_prefix, "shell", "am", "broadcast", "-a", "android.intent.action.ACCOUNT_SYNC")
    return f"Play Store prep taps: {tapped}"


def stop_uiautomator(serial: Optional[str] = None) -> None:
    """Останавливает фоновый uiautomator-сервер, чтобы он не блокировал `uiautomator dump` в Frida-скриптах."""
    ser = serial or ensure_adb_connected()
    if not ser:
        return
    try:
        _adb(
            "-s", ser, "shell",
            "am force-stop com.github.uiautomator.test; am force-stop com.github.uiautomator",
            timeout=15,
        )
    except Exception:
        pass


def full_prep() -> str:
    """Открывает Play Store, затем запускает Google One и проходит его онбординг."""
    serial = ensure_adb_connected()
    adb_prefix = ["-s", serial] if serial else []
    play_res = ensure_play_store_account(max_steps=8)
    g1_res = skip_google_one_onboarding(max_steps=12)
    _adb(*adb_prefix, "shell", "am", "broadcast", "-a", "android.intent.action.ACCOUNT_SYNC")
    stop_uiautomator(serial)
    return f"{play_res}; {g1_res}"


def ensure_play_store() -> str:
    """Устанавливает официальный Google Play Store (Phonesky.apk) поверх заглушки LicenseChecker через tmpfs-overlay."""
    serial = ensure_adb_connected()
    if not serial:
        return "Play Store skipped: no adb"
    adb = lambda *a, **k: _adb("-s", serial, *a, **k)

    r = adb("shell", "pm", "path", "com.android.vending", timeout=15)
    vending_path = (r.stdout or "").strip()
    if "package:" in vending_path and "LicenseChecker" not in vending_path:
        return "Play Store already installed"

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    apk = os.path.join(here, "apks", "play-store.apk")
    perm = os.path.join(here, "apks", "privapp-permissions-phonesky.xml")
    if not (os.path.isfile(apk) and os.path.isfile(perm)):
        return "Play Store APK missing in apks/"

    adb("root", timeout=20)
    time.sleep(2)
    ensure_adb_connected(target=serial)

    adb("shell", "mkdir -p /data/local/ps_overlay/priv_upper/Phonesky /data/local/ps_overlay/perm_upper", timeout=15)
    push1 = adb("push", apk, "/data/local/ps_overlay/priv_upper/Phonesky/Phonesky.apk", timeout=120)
    push2 = adb("push", perm, "/data/local/ps_overlay/perm_upper/privapp-permissions-phonesky.xml", timeout=30)
    if push1.returncode != 0 or push2.returncode != 0:
        return "Play Store push failed"

    setup_cmd = (
        "set -e; "
        "mkdir -p /dev/ps_ovl; "
        "mount | grep -q ' /dev/ps_ovl ' || mount -t tmpfs tmpfs /dev/ps_ovl; "
        "mkdir -p /dev/ps_ovl/priv_upper/Phonesky /dev/ps_ovl/priv_work /dev/ps_ovl/perm_upper /dev/ps_ovl/perm_work; "
        "cp /data/local/ps_overlay/priv_upper/Phonesky/Phonesky.apk /dev/ps_ovl/priv_upper/Phonesky/Phonesky.apk; "
        "cp /data/local/ps_overlay/perm_upper/privapp-permissions-phonesky.xml /dev/ps_ovl/perm_upper/privapp-permissions-phonesky.xml; "
        "chmod 755 /dev/ps_ovl/priv_upper/Phonesky; "
        "chmod 644 /dev/ps_ovl/priv_upper/Phonesky/Phonesky.apk /dev/ps_ovl/perm_upper/privapp-permissions-phonesky.xml; "
        "chcon -R u:object_r:system_file:s0 /dev/ps_ovl/priv_upper/Phonesky /dev/ps_ovl/perm_upper/privapp-permissions-phonesky.xml 2>/dev/null || true; "
        "mount | grep -q ' /product/app/LicenseChecker ' || mount -t tmpfs tmpfs /product/app/LicenseChecker; "
        "mount | grep -q ' /product/priv-app ' || mount -t overlay overlay -o lowerdir=/product/priv-app,upperdir=/dev/ps_ovl/priv_upper,workdir=/dev/ps_ovl/priv_work /product/priv-app; "
        "mount | grep -q ' /product/etc/permissions ' || mount -t overlay overlay -o lowerdir=/product/etc/permissions,upperdir=/dev/ps_ovl/perm_upper,workdir=/dev/ps_ovl/perm_work /product/etc/permissions; "
        "rm -rf /data/data/com.android.vending /data/user/0/com.android.vending; "
        "setenforce 0 2>/dev/null || true; "
        "stop && start"
    )
    res = adb("shell", setup_cmd, timeout=60)
    if res.returncode != 0:
        return "Play Store overlay failed: " + (res.stderr or res.stdout or "")[:200]

    time.sleep(10)
    for _ in range(20):
        chk = adb("shell", "pm", "path", "com.android.vending", timeout=15)
        if "Phonesky.apk" in (chk.stdout or ""):
            return "Play Store installed OK"
        time.sleep(2)
    return "Play Store install timed out"


def login_play_store(email: str, password: str, totp_secret: str = "") -> str:
    """Sign into Google Play Store directly so BillingClient sees the account."""
    serial = ensure_adb_connected()
    if not serial:
        return "no adb"
    _disable_play_protect(serial)
    ensure_play_store()
    adb = lambda *a, **k: _adb("-s", serial, *a, **k)
    # Launch Play Store
    adb("shell", "am", "start", "-n", "com.android.vending/com.google.android.finsky.activities.MainActivity")
    time.sleep(5)
    d = Device(serial) if Device is not None else None
    if d is None:
        return "uiautomator missing"

    # Tap Sign in / Add account if present
    for lab in ("Sign in", "Add account", "Sign In"):
        el = d(text=lab)
        if el.exists:
            el.click()
            time.sleep(3)
            break

    # If email field appears, fill it
    if d(className="android.widget.EditText").exists:
        d(className="android.widget.EditText").set_text(email)
        time.sleep(1)
        for lab in ("Next", "NEXT"):
            if d(text=lab).exists:
                d(text=lab).click()
                break
        else:
            d.press.enter()
        time.sleep(3)

    # Password
    if d(className="android.widget.EditText").exists:
        d(className="android.widget.EditText").set_text(password)
        time.sleep(1)
        for lab in ("Next", "NEXT"):
            if d(text=lab).exists:
                d(text=lab).click()
                break
        else:
            d.press.enter()
        time.sleep(4)

    # TOTP
    if totp_secret:
        try:
            from utils.account_line import totp_code
            code = totp_code(totp_secret)
            if d(className="android.widget.EditText").exists:
                d(className="android.widget.EditText").set_text(code)
                time.sleep(1)
                d.press.enter()
                time.sleep(3)
        except Exception:
            pass

    # Accept any remaining dialogs
    for lab in ("I agree", "Accept", "Continue", "OK", "Got it", "Yes"):
        el = d(text=lab)
        if el.exists:
            el.click()
            time.sleep(1.5)
    return "play store login attempted"
