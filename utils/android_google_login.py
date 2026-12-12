"""Google account login on Android emulator via uiautomator.

Adapted from https://github.com/aristeia/GoogleAccountSignInScript
"""
import logging
import subprocess
import time
from typing import Optional

logger = logging.getLogger(__name__)

try:
    from uiautomator import Device, JsonRPCError
except ImportError:
    Device = None
    JsonRPCError = Exception


def _adb(*args, timeout=30):
    return subprocess.run(["adb"] + list(args), capture_output=True, text=True, timeout=timeout)


def wait_for_boot(timeout=180) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        r = _adb("shell", "getprop", "sys.boot_completed")
        if r.stdout.strip() == "1":
            return True
        time.sleep(3)
    return False


class AndroidGoogleLogin:
    def __init__(self):
        if Device is None:
            raise RuntimeError("uiautomator package not installed")
        self.d = Device()
        try:
            self.d.orientation = "n"
        except Exception:
            pass

    def _click_if_exists(self, **kwargs) -> bool:
        el = self.d(**kwargs)
        if el.exists:
            el.click.wait()
            return True
        return False

    def login(self, email: str, password: str, totp_secret: str = "") -> str:
        """Perform Google sign-in. Returns a short status string."""
        if not wait_for_boot():
            return "emulator not ready"

        # Open Add Account
        _adb("shell", "am", "start", "-a", "android.settings.ADD_ACCOUNT_SETTINGS")
        time.sleep(3)

        # Tap Google
        if not self._click_if_exists(textMatches="(?i)google"):
            # fallback: first list item
            self.d(className="android.widget.TextView", instance=0).click.wait()
        time.sleep(2)

        # Email
        self.d(className="android.widget.EditText").wait.exists(timeout=10000)
        self.d(className="android.widget.EditText").set_text(email)
        time.sleep(1)
        if not (self._click_if_exists(textMatches=".*(?i)next.*") or
                self._click_if_exists(descriptionMatches=".*(?i)next.*")):
            self.d.press.enter()
        time.sleep(3)

        # Password
        self.d(className="android.widget.EditText").wait.exists(timeout=10000)
        self.d(className="android.widget.EditText").set_text(password)
        time.sleep(1)
        if not (self._click_if_exists(textMatches=".*(?i)next.*") or
                self._click_if_exists(descriptionMatches=".*(?i)next.*")):
            self.d.press.enter()
        time.sleep(4)

        # Optional TOTP
        if totp_secret:
            try:
                from utils.account_line import totp_code
                code = totp_code(totp_secret)
                if self.d(className="android.widget.EditText").exists:
                    self.d(className="android.widget.EditText").set_text(code)
                    time.sleep(1)
                    self.d.press.enter()
                    time.sleep(3)
            except Exception as exc:
                logger.info("TOTP skipped: %s", exc)

        # Dismiss common post-login dialogs
        for pattern in ("(?i)don't sync", "(?i)don't turn on", "(?i)i agree", "(?i)accept", "(?i)skip"):
            self._click_if_exists(textMatches=pattern)
            time.sleep(1)

        return "login sequence finished (check noVNC :6080 if captcha/2FA remains)"


def login_google(email: str, password: str, totp_secret: str = "") -> str:
    """Convenience wrapper used by the bot command."""
    try:
        bot = AndroidGoogleLogin()
        return bot.login(email, password, totp_secret)
    except Exception as exc:
        logger.exception("Android login failed")
        return f"error: {exc}"
