"""Sign in to Google inside the already-open SheerID browser."""
import hashlib
import logging
import os
import re
import time
from typing import Optional

from utils.account_line import totp_code
from utils.sheerid_browser import human_pause

logger = logging.getLogger(__name__)

SIGNIN_URL = (
    "https://accounts.google.com/signin/v2/identifier"
    "?hl=en&flowName=WebLiteSignIn&flowEntry=ServiceLogin"
)


def _goto(page, url: str, **kwargs) -> None:
    """page.goto with retries on transient proxy tunnel failures."""
    last = None
    for attempt in range(3):
        try:
            page.goto(url, **kwargs)
            return
        except Exception as exc:
            last = exc
            if "ERR_TUNNEL_CONNECTION_FAILED" not in str(exc):
                raise
            logger.info("Transient tunnel failure (%s); retry %d/3", exc, attempt + 1)
            human_pause(2.0, 3.0)
    raise last


def login_google(
    page,
    email: str,
    password: str,
    totp_secret: str,
    solver=None,
    manual_2fa=None,
) -> str:
    """Log into Google. Returns 'ok', 'captcha', '2fa' or an error string.

    ``manual_2fa`` is an optional callable returning a one-time code when
    Google asks for it; it is used instead of ``totp_secret`` when the secret
    is empty, so a human can type the code by hand.

    On a Google anti-bot rejection the auth cookies are poisoned, so the
    login is retried once after purging them.
    """
    result = _login_attempt(page, email, password, totp_secret, solver, manual_2fa)
    if result.startswith("google rejected"):
        try:
            page.context.clear_cookies()
            logger.info("Google rejection: cookies purged, retrying login once")
        except Exception as exc:
            logger.info("Cookie purge before retry failed: %s", exc)
        return _login_attempt(page, email, password, totp_secret, solver, manual_2fa)
    return result


def ensure_google_login(
    page,
    email: str,
    password: str,
    totp_secret: str,
    solver=None,
    manual_2fa=None,
) -> str:
    """Log in only when the stored profile session has expired.

    Returns ``'saved-session'`` when the offer page loads without a Google
    sign-in redirect, so a verified account is not asked to sign in again on
    every run. Otherwise the result of ``login_google`` is returned.
    """
    _goto(page, OFFER_URL, wait_until="domcontentloaded", timeout=90000)
    human_pause(1.2, 2.0)
    if not _needs_login(page):
        logger.info("Saved Google session accepted; skipping the sign-in flow")
        return "saved-session"
    return login_google(page, email, password, totp_secret, solver, manual_2fa)


def _needs_login(page) -> bool:
    """True when the offer page bounced to a Google sign-in page."""
    if "accounts.google.com" in (page.url or ""):
        return True
    try:
        if page.locator('input[type="email"], input[name="identifier"]').first.is_visible():
            return True
    except Exception:
        pass
    return False


def profile_dir_for(email: str) -> str:
    """Persistent browser profile directory for one Google account.

    The saved session makes Google treat the browser as a returning device
    and keeps the account signed in between runs. ``GOOGLE_ONE_PROFILE_DIR``
    still overrides the directory for pristine-profile runs.
    """
    override = (os.getenv("GOOGLE_ONE_PROFILE_DIR") or "").strip()
    if override:
        return override
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    local = re.sub(r"[^a-z0-9]", "", (email or "").split("@")[0].lower())[:20] or "account"
    digest = hashlib.sha1((email or "").strip().lower().encode()).hexdigest()[:8]
    return os.path.join(repo_root, ".playwright", f"profile-google-{local}-{digest}")


def _login_attempt(
    page,
    email: str,
    password: str,
    totp_secret: str,
    solver=None,
    manual_2fa=None,
) -> str:
    _goto(page, SIGNIN_URL, wait_until="domcontentloaded", timeout=90000)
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

    # 2FA: auto-generated from the secret, or a code from the manual callback.
    # The code field on Google's ootp page is input[name="Pin"], and Google may
    # first show a push-prompt or a method-selection page — handle all variants.
    code = ""
    if totp_secret:
        code = totp_code(totp_secret)
    elif manual_2fa is not None:
        try:
            code = (manual_2fa() or "").strip()
        except Exception as exc:
            logger.info("Manual 2FA callback failed: %s", exc)
    if code:
        for attempt in range(4):
            url = page.url or ""
            if "selection" in url:
                _select_authenticator(page)
            if _type_first(
                page,
                'input[name="Pin"], input[name="totpPin"], #totpPin, input[type="tel"]',
                code,
                timeout=5000,
            ):
                _click_next(page)
                human_pause(1.5, 2.2)
                url = page.url or ""
                if "challenge" not in url and "totp" not in url:
                    break
                logger.info("2FA code did not advance (attempt %d)", attempt + 1)
                if totp_secret:
                    # The 30s window may have rolled over; regenerate and retry.
                    code = totp_code(totp_secret)
                # The default 2FA method may not be TOTP — the Android
                # security-code page also exposes a Pin field. Switch to the
                # Google Authenticator option and retry.
                if _click_try_another(page):
                    _select_authenticator(page)
                continue
            # No code field visible (push prompt or method selection).
            if _click_try_another(page):
                _select_authenticator(page)
            else:
                human_pause(0.8, 1.0)

    page.wait_for_timeout(2500)
    url = page.url or ""
    if "challenge" in url or "totp" in url:
        return "2fa still required"
    if "myaccount.google.com" in url or ("google.com" in url and "signin" not in url and "accounts.google.com" not in url):
        logger.info("Google login finished: %s", url)
        return "ok"
    if "identifier" not in url:
        logger.info("Google login finished: %s", url)
        return "ok"
    return "login did not finish: " + url


def _select_authenticator(page) -> bool:
    """On the 2FA selection page, pick the Google Authenticator code option."""
    for selector in (
        'button:has-text("Google Authenticator")',
        'div[role="button"]:has-text("Google Authenticator")',
        'button:has-text("verification code")',
        'div[role="button"]:has-text("verification code")',
    ):
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=1200):
                loc.click()
                human_pause(1.0, 1.5)
                return True
        except Exception:
            continue
    return False


def _click_try_another(page) -> bool:
    for selector in (
        'button:has-text("Try another way")',
        'div[role="button"]:has-text("Try another way")',
        'a:has-text("Try another way")',
    ):
        try:
            loc = page.locator(selector).first
            if loc.is_visible(timeout=1200):
                loc.click()
                human_pause(1.0, 1.5)
                return True
        except Exception:
            continue
    return False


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

_OFFER_UNAVAILABLE_MARKERS = (
    "this offer is not available",
    "offer is not available",
    "not available in your country",
    "currently not available",
)


class OfferNotAvailableError(RuntimeError):
    """The Google student offer page is closed for this account/session."""


def _offer_unavailable(page) -> bool:
    """Return True when the offer page reports the offer is not available."""
    try:
        text = page.evaluate(
            "() => (document.body && document.body.innerText || '').toLowerCase()"
        )
    except Exception:
        return False
    if not text:
        return False
    return any(marker in text for marker in _OFFER_UNAVAILABLE_MARKERS)


_JS_CLICK_OFFER_BUTTON = """() => {
    const want = ['Continue', 'Get student offer', 'Verify'];
    const els = Array.from(document.querySelectorAll('button,a[role=button],a'));
    for (const w of want) {
        for (const el of els) {
            const t = (el.innerText || el.textContent || '').trim();
            if (t !== w) continue;
            if (!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)) continue;
            el.click();
            return t;
        }
    }
    return null;
}"""


def _click_with_fallback(loc) -> None:
    """Click, degrading to a force click and a DOM click when an overlay blocks it.

    Stacked modals leave lower candidates covered: the default click waits the
    full actionability timeout and then raises, which stalls the offer flow.
    """
    try:
        loc.click(timeout=8000)
        return
    except Exception:
        pass
    try:
        loc.click(force=True, timeout=5000)
        return
    except Exception:
        pass
    loc.evaluate("el => el.click()")


def capture_offer_url(page) -> str:
    """Open the student offer and return the SheerID URL it redirects to.

    Raises ``OfferNotAvailableError`` when the offer page reports the offer is
    closed, so callers can report the reason instead of a bare
    "SheerID link not found".
    """
    _goto(page, OFFER_URL, wait_until="domcontentloaded", timeout=90000)
    human_pause(1.5, 2.5)
    # The offer page renders its action buttons via JS after load; wait for one to
    # appear before checking state or clicking, otherwise the click loop finds
    # nothing and exits early.
    try:
        page.wait_for_selector(
            'button:has-text("Get student offer"),button:has-text("Verify"),'
            'button:has-text("Continue"),a[href*="sheerid.com"]',
            timeout=25000,
        )
    except Exception:
        # No offer button appeared: a stale page can render only a "Refresh"
        # button. Refresh once so the real state (closed text or action
        # buttons) is what the checks below act on.
        try:
            refresh = page.locator('button:has-text("Refresh")').first
            if refresh.is_visible(timeout=2000):
                refresh.click()
                page.wait_for_timeout(6000)
        except Exception:
            pass
    if _offer_unavailable(page):
        raise OfferNotAvailableError(
            "The Google student offer is not available for this account "
            "(offer page reports it is closed). The campaign may reopen later; "
            "retry after some time."
        )
    # Some accounts show a "Get student offer" button that opens a modal with a
    # "Continue" button before the SheerID redirect, so click through up to a few
    # steps instead of a single click. "Get student offer" stays last so that once
    # the modal is open its "Continue" is clicked before re-clicking the opener.
    selectors = (
        'a[href*="sheerid.com"]',
        'button:has-text("Verify")',
        'button:has-text("Continue")',
        'a:has-text("Verify")',
        'a:has-text("Continue")',
        'button:has-text("Get student offer")',
    )
    for step in range(4):
        clicked_selector = None
        for selector in selectors:
            try:
                locs = page.locator(selector)
                for i in range(locs.count()):
                    loc = locs.nth(i)
                    if loc.is_visible():
                        _click_with_fallback(loc)
                        clicked_selector = selector
                        break
                if clicked_selector is not None:
                    break
            except Exception as exc:
                print(f"[offer] step={step} selector={selector!r} failed: {exc}", flush=True)
                continue
        if clicked_selector is None:
            # Stacked modals can leave every Playwright-visible candidate
            # covered by an overlay; a direct DOM click still reaches the
            # topmost handler. Prefer "Continue" over re-clicking the opener.
            try:
                js_clicked = page.evaluate(_JS_CLICK_OFFER_BUTTON)
                if js_clicked:
                    clicked_selector = f"js:{js_clicked}"
            except Exception as exc:
                print(f"[offer] step={step} js-click-failed {exc!r}", flush=True)
        print(f"[offer] step={step} clicked={clicked_selector!r} url={page.url}", flush=True)
        page.wait_for_timeout(4000)
        url = page.url or ""
        print(f"[offer] step={step} after-wait url={url}", flush=True)
        if "sheerid.com" in url:
            return url
        if clicked_selector is None:
            try:
                btns = page.evaluate(
                    "() => Array.from(document.querySelectorAll('button,a[role=button],a'))"
                    ".slice(0,50).map(function(b){return {t:(b.innerText||b.textContent||'').trim().slice(0,45),"
                    "vis: !!(b.offsetWidth||b.offsetHeight||b.getClientRects().length),"
                    "href:(b.getAttribute('href')||'').slice(0,60)};})"
                    ".filter(function(x){return x.t;})"
                )
                print(f"[offer] no-click buttons={btns}", flush=True)
            except Exception as exc:
                print(f"[offer] dump-failed {exc!r}", flush=True)
            break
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
