"""Sign in to Google inside the already-open SheerID browser."""
import logging
import time
from typing import Optional

from utils.account_line import totp_code
from utils.sheerid_browser import human_pause

logger = logging.getLogger(__name__)

SIGNIN_URL = (
    "https://accounts.google.com/signin/v2/identifier"
    "?hl=en&flowName=GlifWebSignIn&flowEntry=ServiceLogin"
)


def login_google(page, email: str, password: str, totp_secret: str, solver=None) -> str:
    """Log into Google. Returns 'ok', 'captcha', '2fa' or an error string."""
    page.goto(SIGNIN_URL, wait_until="domcontentloaded", timeout=90000)
    human_pause(1.2, 2.0)

    # Email step
    if not _type_first(page, 'input[type="email"], input[name="identifier"]', email, timeout=20000):
        return "email field not found"
    if not _click_next(page):
        return "next button not found after email"
    human_pause(1.5, 2.5)

    # Wait for password field or challenge
    password_ok = False
    for _ in range(8):
        url = page.url or ""
        if "/signin/rejected" in url or "rejected" in url:
            return "google rejected the browser (anti-bot). Try a different proxy or residential IP."
        if _type_first(page, 'input[type="password"], input[name="Passwd"]', password, timeout=3000):
            password_ok = True
            break
        # Check for captcha / challenge
        if "challenge" in url or "captcha" in url.lower():
            _maybe_solve_captcha(page, solver)
            human_pause(1.0, 1.5)
            continue
        human_pause(0.8, 1.2)

    if not password_ok:
        url = page.url or ""
        return f"password field not found (url={url[:120]})"

    if not _click_next(page):
        return "next button not found after password"
    human_pause(1.8, 2.5)
    _maybe_solve_captcha(page, solver)

    # 2FA
    if totp_secret:
        for _ in range(5):
            if _type_first(page, 'input[name="totpPin"], #totpPin, input[type="tel"]', totp_code(totp_secret), timeout=4000):
                _click_next(page)
                human_pause(1.5, 2.2)
                break
            human_pause(0.8, 1.0)

    page.wait_for_timeout(2500)
    url = page.url or ""
    if "myaccount.google.com" in url or ("google.com" in url and "signin" not in url and "accounts.google.com" not in url):
        logger.info("Google login finished: %s", url)
        return "ok"
    if "challenge" in url or "totp" in url:
        return "2fa still required"
    return "ok" if "accounts.google.com" not in url else "login did not finish: " + url


def _type_first(page, selector: str, value: str, timeout: int = 15000) -> bool:
    try:
        loc = page.locator(selector).first
        loc.wait_for(state="visible", timeout=timeout)
        loc.click()
        human_pause(0.2, 0.5)
        loc.fill("")
        loc.type(value, delay=80)
        return True
    except Exception as exc:
        logger.info("Field %s not ready: %s", selector, exc)
        return False


def _click_next(page) -> bool:
    selectors = (
        "#identifierNext",
        "#passwordNext",
        "#totpNext",
        'button:has-text("Next")',
        'button:has-text("Далее")',
        'div[role="button"]:has-text("Next")',
        'div[role="button"]:has-text("Далее")',
        '[jsname="LgbsSe"]',
    )
    for selector in selectors:
        try:
            btn = page.locator(selector).first
            if btn.is_visible(timeout=1200):
                btn.click()
                return True
        except Exception:
            continue
    return False


def _maybe_solve_captcha(page, solver) -> None:
    if solver is None:
        return
    try:
        frame = page.locator('iframe[src*="recaptcha"]').first
        if not frame.count():
            return
        src = frame.get_attribute("src") or ""
        sitekey = ""
        if "k=" in src:
            sitekey = src.split("k=", 1)[1].split("&", 1)[0]
        if not sitekey:
            return
        token = solver.solve_hcaptcha(sitekey=sitekey, page_url=page.url)
        if not token:
            return
        page.evaluate(
            """(token) => {
                const el = document.querySelector('#g-recaptcha-response, textarea[name="g-recaptcha-response"]');
                if (el) { el.value = token; el.innerHTML = token; }
            }""",
            token,
        )
        logger.info("Google captcha token written")
    except Exception as exc:
        logger.info("Google captcha step skipped: %s", exc)


OFFER_URL = "https://one.google.com/ai-student"


def capture_offer_url(page) -> str:
    """Open the student offer and return the SheerID URL it redirects to."""
    page.goto(OFFER_URL, wait_until="domcontentloaded", timeout=90000)
    human_pause(1.5, 2.5)
    for selector in (
        'a[href*="sheerid.com"]',
        'button:has-text("Verify")',
        'button:has-text("Continue")',
        'a:has-text("Verify")',
        'a:has-text("Continue")',
    ):
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=2000):
                loc.click()
                break
        except Exception:
            continue
    page.wait_for_timeout(4000)
    url = page.url or ""
    if "sheerid.com" in url:
        return url
    try:
        href = page.locator('a[href*="sheerid.com"]').first.get_attribute("href")
        if href:
            return href
    except Exception:
        pass
    return url
