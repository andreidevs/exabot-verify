"""Google login -> student offer -> SheerID verificationId, end to end.

Usage:
    python scripts/google_one_link.py "email:password:totp_secret"
    python scripts/google_one_link.py --manual-2fa
    python scripts/google_one_link.py --run --headless "email:password:secret"

The persistent profile per Google account (see utils.google_login.profile_dir_for)
makes Google treat the browser as a returning device, keeps the account signed
in between runs and lowers the challenge rate (pydoll / hexium practice).
SHEERID_PROXY from .env is used as the exit IP, the same residential proxy the
bot uses. A verification SheerID closes with fraud rules is burned: the offer
page is re-clicked for a NEW verificationId instead of retrying the dead one.
"""
import argparse
import getpass
import logging
import os
import secrets
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import config  # noqa: E402  loads .env into os.environ

from one.sheerid_verifier import SheerIDVerifier  # noqa: E402
from utils.account_line import parse_account_line  # noqa: E402
from utils.captcha_solver import CaptchaSolver  # noqa: E402
from utils.gmail_inbox import configure_gmail_inbox  # noqa: E402
from utils.google_login import (  # noqa: E402
    OfferNotAvailableError,
    capture_offer_url,
    ensure_google_login,
    profile_dir_for,
)
from utils.sheerid_browser import SheerIDBrowser  # noqa: E402

# One persistent profile per Google account keeps the signed-in session, so a
# verified account is not asked to log in again. GOOGLE_ONE_PROFILE_DIR still
# overrides the directory for pristine-profile runs (no localStorage pollution
# from earlier rrk=46 attempts).
#
# A verification that SheerID closes with fraud rules is burned; the offer
# page is re-clicked for a NEW verificationId instead of retrying the dead one.
MAX_ATTEMPTS = 3
GOOGLE_HOME = "https://accounts.google.com/"


def _resolve_account(args) -> dict:
    if args.account:
        account = parse_account_line(args.account)
        if not account:
            raise SystemExit("Bad account line. Format: email:password:totp_secret")
        return account
    email = input("Google email: ").strip()
    password = getpass.getpass("Google password: ").strip()
    totp_secret = (
        "" if args.manual_2fa
        else input("TOTP secret (blank = type the code by hand): ").strip()
    )
    return {"email": email, "password": password, "totp_secret": totp_secret}


def _sticky_proxy(proxy: str) -> str:
    if not proxy or "decodo.com" not in proxy:
        return proxy
    try:
        scheme, rest = proxy.split("://", 1)
        auth, hostport = rest.rsplit("@", 1)
        user, sep, password = auth.partition(":")
    except ValueError:
        return proxy
    if not sep or user.startswith("user-"):
        return proxy
    user = "user-%s-country-us-session-%s-sessionduration-30" % (
        user,
        secrets.token_hex(4),
    )
    return "%s://%s:%s@%s" % (scheme, user, password, hostport)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Log in to Google, capture the SheerID student offer and print "
            "the verificationId; --run continues into the full verification."
        )
    )
    parser.add_argument(
        "account",
        nargs="?",
        help="email:password:totp_secret (interactive prompts when omitted)",
    )
    parser.add_argument(
        "--manual-2fa",
        action="store_true",
        help="prompt for the 2FA code instead of using a TOTP secret",
    )
    parser.add_argument(
        "--headless", action="store_true", help="run without a visible window"
    )
    parser.add_argument(
        "--proxy",
        default="",
        help="override SHEERID_PROXY (http://user:pass@host:port)",
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="run the full SheerID verification after capturing the link",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="debug logging"
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    account = _resolve_account(args)
    if configure_gmail_inbox(account):
        print(f"SheerID email: {account['email']} via the Gmail inbox (IMAP)")
    profile_dir = profile_dir_for(account.get("email", ""))
    proxy = _sticky_proxy((args.proxy or os.getenv("SHEERID_PROXY") or "").strip())
    if proxy:
        os.environ["SHEERID_PROXY"] = proxy

    manual_2fa = None
    if args.manual_2fa and not account.get("totp_secret"):
        manual_2fa = lambda: input("Enter the 2FA code from your authenticator: ").strip()

    os.makedirs(profile_dir, exist_ok=True)
    browser = SheerIDBrowser(
        verification_id="",
        url=GOOGLE_HOME,
        headless=args.headless,
        proxy=proxy,
        profile_dir=profile_dir,
    )
    browser.open()
    burned_ids: list = []
    try:
        try:
            solver = CaptchaSolver()
        except Exception:
            solver = None
        status = ensure_google_login(
            browser.page,
            account["email"],
            account["password"],
            account["totp_secret"],
            solver,
            manual_2fa=manual_2fa,
        )
        print(f"Google login: {status}")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            offer = capture_offer_url(browser.page) or ""
            verification_id = SheerIDVerifier.parse_verification_id(offer)
            print(f"[attempt {attempt}] SheerID URL:     {offer}")
            print(f"[attempt {attempt}] Verification ID: {verification_id or '(not found)'}")
            if "sheerid.com" not in offer:
                print(f"Logged in, but no SheerID link was found. Last URL: {offer}")
                return 1
            if not verification_id:
                if args.run:
                    print("Cannot run verification: no verificationId in the offer URL.")
                    return 1
                return 0
            if verification_id in burned_ids:
                print(
                    f"SheerID handed back the same burned verification "
                    f"({verification_id}); the offer page has no new link for "
                    "this account yet. Try again later or use another account."
                )
                return 1
            if not args.run:
                return 0
            with SheerIDVerifier(verification_id) as verifier:
                verifier.attach_browser(browser)
                result = verifier.verify()
                verifier.detach_browser()
            print()
            print("=" * 60)
            print(f"Verification Result (attempt {attempt}/{MAX_ATTEMPTS}):")
            print("=" * 60)
            print(f"Status: {'Success' if result['success'] else 'Failed'}")
            print(f"Message: {result['message']}")
            if result.get("redirect_url"):
                print(f"Redirect URL: {result['redirect_url']}")
            print("=" * 60)
            if result["success"]:
                return 0
            if getattr(verifier, "burned", False):
                burned_ids.append(verification_id)
                print(
                    f"Verification {verification_id} is burned (fraud rules); "
                    "asking the offer page for a new verificationId..."
                )
                continue
            return 1
        return 1
    except OfferNotAvailableError as exc:
        print(f"Offer not available: {exc}")
        return 2
    except Exception as exc:
        print(f"Flow failed: {exc}")
        return 1
    finally:
        browser.close()


if __name__ == "__main__":
    sys.exit(main())