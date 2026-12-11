"""Disposable inboxes that let the bot finish SheerID's email loop alone.

SheerID's ``emailLoop`` step sends a token to the address that was submitted in
the personal-info step. The generated school address (``name@psu.edu``) has no
mailbox, so that message can never be read, and SheerID refuses to cancel the
step (``invalidStep``). The only way to finish the flow is to read the message.

This module opens a real inbox through a public disposable-mail API (no account
and no key), waits for the SheerID message and returns the token it contains.
A human click on the link and this token do the same thing.

Supported providers: ``guerrilla`` (default) and ``mailtm``.

Environment:

* ``TEMP_EMAIL_ENABLED`` - ``0`` disables the inbox and keeps the old school
  address behaviour (default ``1``).
* ``TEMP_EMAIL_PROVIDER`` - ``guerrilla`` or ``mailtm``.
* ``TEMP_EMAIL_TIMEOUT`` - seconds to wait for the SheerID message (default 420).
* ``TEMP_EMAIL_POLL`` - seconds between inbox checks (default 5).
"""
import logging
import os
import random
import re
import string
import time
from typing import Callable, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

GUERRILLA_API = "https://api.guerrillamail.com/ajax.php"
MAILTM_API = "https://api.mail.tm"
MAILGW_API = "https://api.mail.gw"
BROWSER_UA = "Mozilla/5.0"

# The SheerID mail carries a link that ends with ``?emailToken=<token>``.
TOKEN_IN_LINK = re.compile(r"emailToken=([A-Za-z0-9_-]+)")
# The whole verification link, so the browser can open it like a click.
LINK_IN_TEXT = re.compile(r"https?://[^\s\"'<>]*[?&]emailToken=[A-Za-z0-9_-]+")
# Some messages show the six digit code only.
CODE_ONLY = re.compile(r"\b(\d{6})\b")
# A user may copy the token alone, without the rest of the link.
LONE_TOKEN = re.compile(r"[A-Za-z0-9_-]{8,}")

DEFAULT_TIMEOUT = 420.0
DEFAULT_API_TIMEOUT = 12.0
DEFAULT_POLL = 5.0
# How often a waiting inbox reports its elapsed time to the caller.
WAIT_REPORT_SECONDS = 30.0


def is_enabled() -> bool:
    """Return True when a disposable inbox should be used."""
    value = (os.getenv("TEMP_EMAIL_ENABLED") or "1").strip().lower()
    return value not in ("0", "false", "no", "off")


def provider_name() -> str:
    """Return the configured provider (``mailtm``, ``mailgw`` or ``guerrilla``).

    mail.tm is the default: Guerrilla's domains (guerrillamailblock.com and
    the sharklasers family) are widely fingerprinted and a frequent
    fraudRulesReject signal. Guerrilla stays as the last fallback.
    """
    value = (os.getenv("TEMP_EMAIL_PROVIDER") or "mailtm").strip().lower()
    return value if value in ("guerrilla", "mailtm", "mailgw") else "mailtm"


def _api_timeout() -> float:
    """Seconds allowed for one mailbox API call.

    A mailbox provider that hangs must not hold a verification for 30 seconds
    per provider, because ``create_inbox`` walks the whole list.
    """
    try:
        return float(os.getenv("TEMP_EMAIL_API_TIMEOUT") or DEFAULT_API_TIMEOUT)
    except ValueError:
        return DEFAULT_API_TIMEOUT


def _timeout() -> float:
    try:
        return float(os.getenv("TEMP_EMAIL_TIMEOUT") or DEFAULT_TIMEOUT)
    except ValueError:
        return DEFAULT_TIMEOUT


def _poll_interval() -> float:
    try:
        return float(os.getenv("TEMP_EMAIL_POLL") or DEFAULT_POLL)
    except ValueError:
        return DEFAULT_POLL


def _sheerid_proxy() -> str:
    """Return the configured SheerID proxy (shared by the mailboxes)."""
    value = (os.getenv("SHEERID_PROXY") or "").strip()
    if not value:
        try:
            import config as _config

            value = (getattr(_config, "SHEERID_PROXY", "") or "").strip()
        except Exception:
            value = ""
    return value


def _proxy_kwargs() -> Dict:
    """Keyword arguments that apply the configured proxy to an httpx client."""
    proxy = _sheerid_proxy()
    return {"proxy": proxy} if proxy else {}


def extract_email_token(text: str) -> Optional[str]:
    """Return the SheerID email token inside ``text``, or None.

    The token is taken from the ``emailToken=`` link first, because that is the
    exact value the verification expects. A six digit code is used only when the
    message shows no link.
    """
    if not text:
        return None
    match = TOKEN_IN_LINK.search(text)
    if match:
        return match.group(1)
    # The token copied by itself: no link, no label, nothing else in the message.
    bare = text.strip().strip("\"'`<>.,;:")
    if LONE_TOKEN.fullmatch(bare):
        return bare
    match = CODE_ONLY.search(text)
    if match:
        return match.group(1)
    return None


def extract_email_link(text: str) -> Optional[str]:
    """Return the full verification link inside ``text``, or None.

    Opening this link in the browser is the same action as a click in the
    email, and SheerID's fraud rules accept it more often than a JSON post of
    the bare token.
    """
    if not text:
        return None
    cleaned = text.replace("&amp;", "&")
    match = LINK_IN_TEXT.search(cleaned)
    if not match:
        return None
    return match.group(0).rstrip(".,;:)]\"'")


class TempInbox:
    """A public mailbox that the verification can read its email from."""

    provider = "generic"

    def __init__(self, address: str):
        self.address = address
        self.last_error = ""
        # The verification link of the last email that carried one.
        self.last_link = ""
        self.created_at = time.time()

    # -- provider hooks -------------------------------------------------
    def _messages(self) -> List[Dict]:
        raise NotImplementedError

    # -- shared logic ---------------------------------------------------
    def _sheerid_texts(self) -> List[str]:
        """Return the text of the messages that look like a SheerID mail."""
        texts: List[str] = []
        for message in self._messages():
            sender = str(message.get("sender") or "").lower()
            subject = str(message.get("subject") or "")
            body = str(message.get("body") or "")
            haystack = f"{sender} {subject} {body}".lower()
            if "sheerid" not in haystack and "emailtoken" not in haystack:
                continue
            texts.append(f"{subject}\n{body}")
        return texts

    def wait_for_token(
        self,
        timeout: Optional[float] = None,
        interval: Optional[float] = None,
        on_wait: Optional[Callable[[int, int], None]] = None,
    ) -> Optional[str]:
        """Wait for the SheerID mail and return its token, or None on timeout.

        ``on_wait`` is called about every 30 seconds with the elapsed and total
        seconds, so the Telegram status can say that the bot is still waiting
        for the email instead of only counting time.
        """
        timeout = _timeout() if timeout is None else timeout
        interval = _poll_interval() if interval is None else interval
        deadline = time.monotonic() + timeout
        next_report = WAIT_REPORT_SECONDS
        while True:
            try:
                for text in self._sheerid_texts():
                    token = extract_email_token(text)
                    if token:
                        self.last_link = extract_email_link(text) or ""
                        logger.info(
                            "SheerID email found in the temporary inbox (%s)",
                            self.provider,
                        )
                        return token
            except Exception as exc:  # network hiccup: keep waiting
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Temporary inbox check failed: %s", self.last_error)
            elapsed = timeout - max(0.0, deadline - time.monotonic())
            if on_wait is not None and elapsed >= next_report and elapsed < timeout:
                next_report += WAIT_REPORT_SECONDS
                try:
                    on_wait(int(elapsed), int(timeout))
                except Exception:  # a status edit must never stop the wait
                    pass
            if time.monotonic() >= deadline:
                logger.warning(
                    "No SheerID email arrived in %s seconds (%s)",
                    int(timeout),
                    self.provider,
                )
                return None
            time.sleep(interval)


class GuerrillaMailInbox(TempInbox):
    """Inbox from Guerrilla Mail (free, no account, unknown address allowed)."""

    provider = "guerrilla"

    def __init__(self, address: str, sid_token: str, client: httpx.Client):
        super().__init__(address)
        self._sid = sid_token
        self._client = client
        self._seen: set = set()

    @classmethod
    def create(cls, first_name: str = "", last_name: str = "") -> "GuerrillaMailInbox":
        client = httpx.Client(
            timeout=httpx.Timeout(_api_timeout(), connect=min(6.0, _api_timeout())),
            headers={"User-Agent": BROWSER_UA},
            **_proxy_kwargs(),
        )
        data = cls._call(client, f="get_email_address", site="sharklasers.com")
        sid = data.get("sid_token")
        address = data.get("email_addr")
        if not sid or not address:
            client.close()
            raise RuntimeError("Guerrilla Mail did not return an address")
        inbox = cls(address, sid, client)
        local_part = cls._local_part(first_name, last_name)
        if local_part:
            try:
                updated = cls._call(
                    client, f="set_email_user", email_user=local_part, sid_token=sid
                )
                if updated.get("email_addr"):
                    inbox.address = updated["email_addr"]
            except Exception as exc:
                logger.info("Keeping the random inbox address (%s)", exc)
        logger.info("Temporary inbox ready: %s", inbox.address)
        return inbox

    @staticmethod
    def _local_part(first_name: str, last_name: str) -> str:
        first = (first_name or "").strip().lower()
        last = (last_name or "").strip().lower()
        digits = "".join(random.choice(string.digits) for _ in range(3))
        if first and last:
            return f"{first}.{last}{digits}"
        return "user" + "".join(random.choice(string.digits) for _ in range(6))

    @staticmethod
    def _call(client: httpx.Client, **params) -> Dict:
        params.setdefault("lang", "en")
        response = client.get(GUERRILLA_API, params=params)
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, dict) else {}

    def _messages(self) -> List[Dict]:
        data = self._call(self._client, f="check_email", seq="0", sid_token=self._sid)
        messages: List[Dict] = []
        for item in data.get("list") or []:
            mail_id = item.get("mail_id")
            if mail_id in self._seen:
                continue
            self._seen.add(mail_id)
            sender = item.get("mail_from") or ""
            subject = item.get("mail_subject") or ""
            body = item.get("mail_body") or item.get("mail_excerpt") or ""
            if not extract_email_token(body):
                # The listing carries only a short excerpt; the SheerID link is
                # in the full body, so it is fetched before the mail is dropped.
                body = self._fetch_body(mail_id) or body
            logger.info("Temporary inbox message from %s: %s", sender, subject)
            messages.append({"sender": sender, "subject": subject, "body": body})
        return messages

    def _fetch_body(self, mail_id) -> str:
        """Return the full body of one message, or an empty string."""
        try:
            data = self._call(
                self._client,
                f="fetch_email",
                email_id=str(mail_id),
                sid_token=self._sid,
            )
        except Exception as exc:  # the excerpt is still usable
            logger.warning("Temporary inbox could not fetch message %s: %s", mail_id, exc)
            return ""
        return str(data.get("mail_body") or data.get("mail_excerpt") or "")


class MailTmInbox(TempInbox):
    """Inbox from mail.tm (free account created on the fly)."""

    provider = "mailtm"

    def __init__(self, address: str, password: str, token: str, client: httpx.Client, api_base: str = MAILTM_API):
        super().__init__(address)
        self._password = password
        self._token = token
        self._client = client
        self._api_base = api_base.rstrip("/")
        self._seen: set = set()

    @classmethod
    def create(cls, first_name: str = "", last_name: str = "", api_base: str = MAILTM_API) -> "MailTmInbox":
        api_base = api_base.rstrip("/")
        client = httpx.Client(
            timeout=httpx.Timeout(_api_timeout(), connect=min(6.0, _api_timeout())),
            headers={"User-Agent": BROWSER_UA},
            **_proxy_kwargs(),
        )
        domains = client.get(f"{api_base}/domains").json()
        domain = ""
        if isinstance(domains, list) and domains:
            domain = str(domains[0].get("domain") or "")
        if not domain:
            client.close()
            raise RuntimeError(f"{api_base} returned no domain")
        local_part = GuerrillaMailInbox._local_part(first_name, last_name)
        address = f"{local_part}@{domain}"
        password = "".join(
            random.choice(string.ascii_letters + string.digits) for _ in range(16)
        )
        created = client.post(
            f"{api_base}/accounts", json={"address": address, "password": password}
        )
        if created.status_code not in (200, 201):
            client.close()
            raise RuntimeError(
                f"{api_base} refused the account (HTTP {created.status_code})"
            )
        token_response = client.post(
            f"{api_base}/token", json={"address": address, "password": password}
        )
        token = (token_response.json() or {}).get("token") if token_response.status_code == 200 else ""
        if not token:
            client.close()
            raise RuntimeError("mail.tm did not return a token")
        logger.info("Temporary inbox ready: %s", address)
        return cls(address, password, token, client, api_base=api_base)

    def _messages(self) -> List[Dict]:
        headers = {"Authorization": f"Bearer {self._token}"}
        listing = self._client.get(f"{self._api_base}/messages", headers=headers)
        listing.raise_for_status()
        payload = listing.json()
        items = payload.get("hydra:member") if isinstance(payload, dict) else payload
        messages: List[Dict] = []
        for item in items or []:
            message_id = item.get("id")
            if not message_id or message_id in self._seen:
                continue
            detail = self._client.get(
                f"{self._api_base}/messages/{message_id}", headers=headers
            )
            detail.raise_for_status()
            data = detail.json() or {}
            self._seen.add(message_id)
            messages.append(
                {
                    "sender": ((data.get("from") or {}).get("address") or ""),
                    "subject": data.get("subject") or "",
                    "body": data.get("text") or data.get("html") or "",
                }
            )
        return messages


def create_inbox(
    first_name: str = "", last_name: str = "", provider: Optional[str] = None
) -> Optional[TempInbox]:
    """Create a disposable inbox, or return None when it is disabled or fails."""
    if not is_enabled():
        return None
    name = (provider or provider_name()).strip().lower()
    order = [name] + [candidate for candidate in ("mailtm", "mailgw", "guerrilla") if candidate != name]
    for candidate in order:
        try:
            if candidate == "mailtm":
                return MailTmInbox.create(first_name, last_name, api_base=MAILTM_API)
            if candidate == "mailgw":
                return MailTmInbox.create(first_name, last_name, api_base=MAILGW_API)
            return GuerrillaMailInbox.create(first_name, last_name)
        except Exception as exc:
            logger.warning("Temporary inbox (%s) failed: %s", candidate, exc)
    return None
