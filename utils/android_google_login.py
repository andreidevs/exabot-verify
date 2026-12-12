"""Login a Google account into a Docker Android emulator via ADB UI automation.

Based on the approach from https://github.com/aristeia/GoogleAccountSignInScript
and classic adb input methods. Works best on budtmo/docker-android images.
"""
import subprocess
import time
import logging

logger = logging.getLogger(__name__)

ADB = "adb"


def adb(*args, timeout=30):
    cmd = [ADB] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def wait_for_boot(timeout=180):
    """Wait until the emulator is fully booted."""
    start = time.time()
    while time.time() - start < timeout:
        r = adb("shell", "getprop", "sys.boot_completed")
        if r.stdout.strip() == "1":
            return True
        time.sleep(3)
    return False


def login_google(email: str, password: str, totp_secret: str = "") -> str:
    """Open Add Account and type credentials.

    If a reCAPTCHA appears, CapSolver can be used when CAPSOLVER_API_KEY is set.
    Full automatic solving of Android UI captchas is limited; check noVNC :6080.
    """
    """Open Add Account and type credentials. Returns status string."""
    if not wait_for_boot():
        return "emulator not ready"

    # Open Add Account screen
    adb("shell", "am", "start", "-a", "android.settings.ADD_ACCOUNT_SETTINGS")
    time.sleep(3)

    # Tap Google (coordinates are approximate for 1080x1920 / Galaxy S10 skin;
    # adjust if the image uses a different resolution)
    adb("shell", "input", "tap", "540", "600")
    time.sleep(2)

    # Type email
    adb("shell", "input", "text", email.replace(" ", "%s"))
    adb("shell", "input", "keyevent", "66")  # ENTER
    time.sleep(3)

    # Type password
    adb("shell", "input", "text", password.replace(" ", "%s"))
    adb("shell", "input", "keyevent", "66")
    time.sleep(4)

    if totp_secret:
        try:
            from utils.account_line import totp_code
            code = totp_code(totp_secret)
            adb("shell", "input", "text", code)
            adb("shell", "input", "keyevent", "66")
            time.sleep(3)
        except Exception as exc:
            logger.info("TOTP step skipped: %s", exc)

    return "login sequence sent (check noVNC on port 6080 if 2FA/captcha appears)"
