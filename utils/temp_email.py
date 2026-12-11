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
import email
from email import header as email_header
from email import utils as email_utils
import imaplib
import logging
import os
import random
import re
import ssl
import string
import time
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import httpx

logger = logging.getLogger(__name__)

GUERRILLA_API = "https://api.guerrillamail.com/ajax.php"
MAILTM_API = "https://api.mail.tm"
MAILGW_API = "https://api.mail.gw"
# Порядок перебора одноразовых провайдеров: сначала живые, проблемный mail.gw в конце.
DISPOSABLE_PROVIDERS = ("mailtm", "guerrilla", "mailgw")
BROWSER_UA = "Mozilla/5.0"

# Автоопределение IMAP-сервера по домену, если IMAP_HOST не задан явно.
IMAP_HOST_BY_DOMAIN = {
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "outlook.com": "outlook.office365.com",
    "hotmail.com": "outlook.office365.com",
    "live.com": "outlook.office365.com",
    "msn.com": "outlook.office365.com",
    "yandex.ru": "imap.yandex.ru",
    "yandex.com": "imap.yandex.ru",
    "ya.ru": "imap.yandex.ru",
    "mail.ru": "imap.mail.ru",
    "bk.ru": "imap.mail.ru",
    "inbox.ru": "imap.mail.ru",
    "list.ru": "imap.mail.ru",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
    "mac.com": "imap.mail.me.com",
    "yahoo.com": "imap.mail.yahoo.com",
    "ymail.com": "imap.mail.yahoo.com",
    "fastmail.com": "imap.fastmail.com",
    "fastmail.fm": "imap.fastmail.com",
    "zoho.com": "imap.zoho.com",
    "gmx.com": "imap.gmx.com",
    "gmx.net": "imap.gmx.com",
}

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
    """Return the configured provider (``mailtm``, ``mailgw``, ``guerrilla`` or ``imap``)."""
    value = (os.getenv("TEMP_EMAIL_PROVIDER") or "mailtm").strip().lower()
    return value if value in ("mailtm", "mailgw", "guerrilla", "imap") else "mailtm"


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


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


def _use_proxy() -> bool:
    """Использовать ли SHEERID_PROXY для API временных почт (по умолчанию выключено)."""
    return _env_flag("TEMP_EMAIL_USE_PROXY", default=False)


def _proxy_kwargs() -> Dict:
    """Вернуть настройки прокси для httpx.Client временной почты, если это явно включено."""
    if not _use_proxy():
        return {}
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

    def close(self) -> None:
        """Освободить ресурсы почтового клиента."""
        client = getattr(self, "_client", None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            self._client = None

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
        try:
            data = cls._call(client, f="get_email_address", site="sharklasers.com")
            sid = data.get("sid_token")
            address = data.get("email_addr")
            if not sid or not address:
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
        except Exception:
            client.close()
            raise
        logger.info("Temporary inbox ready: %s", inbox.address)
        return inbox

    @staticmethod
    def _local_part(first_name: str, last_name: str) -> str:
        first = re.sub(r"[^a-z0-9]+", "", (first_name or "").strip().lower())
        last = re.sub(r"[^a-z0-9]+", "", (last_name or "").strip().lower())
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

    def __init__(
        self,
        address: str,
        password: str,
        token: str,
        client: httpx.Client,
        api_base: str = MAILTM_API,
        provider_label: Optional[str] = None,
    ):
        super().__init__(address)
        self._password = password
        self._token = token
        self._client = client
        self._api_base = api_base.rstrip("/")
        if provider_label:
            self.provider = provider_label
        elif "mail.gw" in self._api_base:
            self.provider = "mailgw"
        self._seen: set = set()

    @staticmethod
    def _local_part(first_name: str, last_name: str) -> str:
        """Сформировать имя ящика без точек, т.к. mail.tm удаляет точки при регистрации."""
        first = re.sub(r"[^a-z0-9]+", "", (first_name or "").strip().lower())
        last = re.sub(r"[^a-z0-9]+", "", (last_name or "").strip().lower())
        digits = "".join(random.choice(string.digits) for _ in range(4))
        if first and last:
            return f"{first}{last}{digits}"
        if first:
            return f"{first}{digits}"
        return "user" + "".join(random.choice(string.digits) for _ in range(6))

    @staticmethod
    def _extract_domains(payload) -> List[str]:
        """Извлечь список доступных доменов из JSON-LD (hydra:member) или обычного списка."""
        if isinstance(payload, dict):
            raw_items = payload.get("hydra:member")
            if raw_items is None:
                raw_items = payload.get("member") or payload.get("domains") or []
        elif isinstance(payload, list):
            raw_items = payload
        else:
            raw_items = []

        active: List[str] = []
        fallback: List[str] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("domain") or "").strip().lower()
            if not name:
                continue
            fallback.append(name)
            if item.get("isActive", True) and not item.get("isPrivate", False):
                active.append(name)
        return active or fallback

    @staticmethod
    def _combine_body(data: Dict) -> str:
        """Объединить text и html (который в mail.tm приходит списком строк) для поиска ссылки."""
        parts: List[str] = []
        text = data.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text)
        html = data.get("html")
        if isinstance(html, list):
            joined = "\n".join(str(chunk) for chunk in html if chunk)
            if joined.strip():
                parts.append(joined)
        elif isinstance(html, str) and html.strip():
            parts.append(html)
        return "\n".join(parts)

    @classmethod
    def create(
        cls,
        first_name: str = "",
        last_name: str = "",
        api_base: str = MAILTM_API,
        provider_label: Optional[str] = None,
    ) -> "MailTmInbox":
        api_base = api_base.rstrip("/")
        client = httpx.Client(
            timeout=httpx.Timeout(_api_timeout(), connect=min(6.0, _api_timeout())),
            headers={"User-Agent": BROWSER_UA},
            **_proxy_kwargs(),
        )
        try:
            domains_response = client.get(f"{api_base}/domains")
            domains_response.raise_for_status()
            domains = cls._extract_domains(domains_response.json())
            if not domains:
                raise RuntimeError(f"{api_base} returned no domain")
            domain = domains[0]
            password = "".join(
                random.choice(string.ascii_letters + string.digits) for _ in range(16)
            )
            created = None
            address = ""
            # При 422 (адрес уже занят) повторяем с новым случайным суффиксом.
            for attempt in range(2):
                local_part = cls._local_part(first_name, last_name)
                if attempt > 0:
                    extra = "".join(random.choice(string.digits) for _ in range(3))
                    local_part = f"{local_part}{extra}"
                address = f"{local_part}@{domain}"
                created = client.post(
                    f"{api_base}/accounts", json={"address": address, "password": password}
                )
                if created.status_code in (200, 201):
                    break
                if created.status_code != 422:
                    break
            if created is None or created.status_code not in (200, 201):
                status = created.status_code if created is not None else "unknown"
                raise RuntimeError(f"{api_base} refused the account (HTTP {status})")

            # Используем адрес из ответа сервера: mail.tm может нормализовать его (например, убрать точки).
            try:
                created_payload = created.json() or {}
            except Exception:
                created_payload = {}
            actual_address = (
                str(created_payload.get("address") or "").strip()
                if isinstance(created_payload, dict)
                else ""
            ) or address

            token_response = client.post(
                f"{api_base}/token",
                json={"address": actual_address, "password": password},
            )
            token_payload = token_response.json() if token_response.status_code == 200 else {}
            token = (
                str(token_payload.get("token") or "").strip()
                if isinstance(token_payload, dict)
                else ""
            )
            if not token:
                raise RuntimeError(
                    f"{api_base} did not return a token (HTTP {token_response.status_code})"
                )
        except Exception:
            client.close()
            raise
        logger.info("Temporary inbox ready: %s", actual_address)
        return cls(
            actual_address,
            password,
            token,
            client,
            api_base=api_base,
            provider_label=provider_label,
        )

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
            sender = (data.get("from") or {}).get("address") or ""
            subject = data.get("subject") or ""
            body = self._combine_body(data)
            logger.info("Temporary inbox message from %s: %s", sender, subject)
            messages.append(
                {
                    "sender": sender,
                    "subject": subject,
                    "body": body,
                }
            )
        return messages


def _decode_mime_header(value: Optional[str]) -> str:
    """Декодировать MIME-заголовок письма (Subject/From) в обычную строку."""
    if not value:
        return ""
    parts: List[str] = []
    try:
        decoded = email_header.decode_header(value)
    except Exception:
        return str(value)
    for chunk, charset in decoded:
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts)


def _extract_recipient_addresses(msg: email.message.Message) -> Set[str]:
    """Собрать все email-адреса получателей из стандартных и пересылочных заголовков."""
    raw_values: List[str] = []
    for header_name in ("To", "Delivered-To", "X-Original-To", "Envelope-To", "Cc"):
        raw_values.extend(msg.get_all(header_name, []) or [])
    recipients: Set[str] = set()
    for _, addr in email_utils.getaddresses(raw_values):
        cleaned = (addr or "").strip().lower()
        if cleaned and "@" in cleaned:
            recipients.add(cleaned)
    return recipients


def _extract_message_body(msg: email.message.Message) -> str:
    """Извлечь текстовую и HTML части письма для поиска ссылки/кода."""
    chunks: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disposition = (part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            content_type = (part.get_content_type() or "").lower()
            if content_type not in ("text/plain", "text/html"):
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                chunks.append(payload.decode(charset, errors="replace"))
            except LookupError:
                chunks.append(payload.decode("utf-8", errors="replace"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            try:
                chunks.append(payload.decode(charset, errors="replace"))
            except LookupError:
                chunks.append(payload.decode("utf-8", errors="replace"))
        else:
            raw_payload = msg.get_payload()
            if isinstance(raw_payload, str):
                chunks.append(raw_payload)
    return "\n".join(chunks)


def _parse_uid_list(search_data: Sequence) -> List[int]:
    """Разобрать список целочисленных UID из ответа IMAP UID SEARCH."""
    if not search_data:
        return []
    first = search_data[0]
    if not first:
        return []
    raw = first.decode("ascii", errors="ignore") if isinstance(first, bytes) else str(first)
    uids: List[int] = []
    for token in raw.split():
        if token.isdigit():
            uids.append(int(token))
    uids.sort()
    return uids


def _quote_imap_folder(folder: str) -> str:
    """Взять имя папки IMAP в кавычки, если в нём есть спецсимволы или пробелы."""
    name = (folder or "INBOX").strip()
    if not name:
        return "INBOX"
    if name.startswith('"') and name.endswith('"'):
        return name
    if any(ch in name for ch in (' ', '[', ']', '/', '\\', '&')):
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return name


def _sanitize_local_part(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "", (value or "").strip().lower())
    cleaned = re.sub(r"\.{2,}", ".", cleaned).strip(".")
    return cleaned


def _infer_imap_host(address: str) -> str:
    if "@" not in (address or ""):
        return ""
    domain = address.rsplit("@", 1)[1].strip().lower()
    return IMAP_HOST_BY_DOMAIN.get(domain, "")


def _default_imap_folders(address: str = "", host: str = "") -> Tuple[str, ...]:
    """Подобрать список папок для поиска писем (INBOX + папка спама провайдера)."""
    env_folders = (os.getenv("IMAP_FOLDER") or "").strip()
    if env_folders:
        parsed = tuple(f.strip() for f in env_folders.split(",") if f.strip())
        if parsed:
            return parsed
    host_l = (host or _infer_imap_host(address) or "").lower()
    if "gmail" in host_l:
        return ("INBOX", "[Gmail]/Spam")
    if "outlook" in host_l or "office365" in host_l or "icloud" in host_l:
        return ("INBOX", "Junk")
    if "yandex" in host_l or "mail.ru" in host_l or "yahoo" in host_l:
        return ("INBOX", "Spam")
    return ("INBOX",)


def _base_email_address(address: str) -> str:
    """Убрать +tag из email, чтобы сопоставить его с базовым логином ящика."""
    cleaned = (address or "").strip().lower()
    if "@" not in cleaned:
        return cleaned
    local, domain = cleaned.split("@", 1)
    return f"{local.split('+', 1)[0]}@{domain}"


class ImapInbox(TempInbox):
    """Чтение писем подтверждения с реального почтового ящика по IMAP (Gmail, Outlook, свой домен)."""

    provider = "imap"

    def __init__(
        self,
        address: str,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        use_ssl: bool = True,
        folders: Sequence[str] = ("INBOX",),
        match_recipient: bool = True,
        mark_seen: bool = False,
        timeout: Optional[float] = None,
        conn_factory: Optional[Callable[[], object]] = None,
    ):
        super().__init__(address)
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._use_ssl = use_ssl
        self._folders = tuple(f.strip() for f in folders if f and f.strip()) or ("INBOX",)
        self._match_recipient = match_recipient
        self._mark_seen = mark_seen
        self._timeout = _api_timeout() if timeout is None else float(timeout)
        self._conn_factory = conn_factory
        self._conn = None
        self._last_uid: Dict[str, int] = {}
        self._seen_uids: Dict[str, Set[int]] = {folder: set() for folder in self._folders}

    @staticmethod
    def build_address(
        *,
        user: str,
        first_name: str = "",
        last_name: str = "",
        base_address: str = "",
        mode: str = "",
        catchall_domain: str = "",
    ) -> Tuple[str, bool, str]:
        """Сформировать целевой адрес и вернуть ``(address, match_recipient, resolved_mode)``."""
        effective_base = (base_address or user or "").strip()
        domain_override = (catchall_domain or "").strip().lower().lstrip("@")
        resolved_mode = (mode or "").strip().lower()
        if not resolved_mode:
            resolved_mode = "catchall" if domain_override else "plus"
        if resolved_mode not in ("plus", "catchall", "base"):
            raise ValueError(
                f"Unsupported IMAP_ADDRESS_MODE={resolved_mode!r}; expected plus, catchall or base"
            )

        if resolved_mode == "catchall":
            domain = domain_override
            if not domain and "@" in effective_base:
                domain = effective_base.rsplit("@", 1)[1].strip().lower()
            if not domain:
                raise RuntimeError("IMAP catchall mode requires IMAP_CATCHALL_DOMAIN or email in IMAP_USER")
            first = _sanitize_local_part(first_name)
            last = _sanitize_local_part(last_name)
            digits = "".join(random.choice(string.digits) for _ in range(3))
            if first and last:
                local = f"{first}.{last}{digits}"
            else:
                local = "user" + "".join(random.choice(string.digits) for _ in range(6))
            return f"{local}@{domain}", True, "catchall"

        if "@" not in effective_base:
            raise RuntimeError("IMAP_USER (or IMAP_ADDRESS) must be a valid email address")
        local, domain = effective_base.split("@", 1)
        domain = domain.strip().lower()
        local = local.strip()

        if resolved_mode == "base":
            return f"{local}@{domain}", False, "base"

        # Режим plus: user+<tag>@domain (поддерживается Gmail, Outlook, Yandex, iCloud, Fastmail).
        root_local = local.split("+", 1)[0]
        first = _sanitize_local_part(first_name).replace(".", "")[:10]
        suffix = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(6))
        tag = f"{first}{suffix}" if first else f"v{suffix}"
        return f"{root_local}+{tag}@{domain}", True, "plus"

    @classmethod
    def create(cls, first_name: str = "", last_name: str = "") -> "ImapInbox":
        user = (os.getenv("IMAP_USER") or "").strip()
        password = (os.getenv("IMAP_PASSWORD") or "").strip()
        base_address = (os.getenv("IMAP_ADDRESS") or "").strip()
        if not user or not password:
            raise RuntimeError("IMAP_USER and IMAP_PASSWORD must be set for TEMP_EMAIL_PROVIDER=imap")

        host = (os.getenv("IMAP_HOST") or "").strip() or _infer_imap_host(base_address or user)
        if not host:
            raise RuntimeError("IMAP_HOST is not set and could not be inferred from IMAP_USER")

        use_ssl = _env_flag("IMAP_SSL", default=True)
        port_raw = (os.getenv("IMAP_PORT") or "").strip()
        if port_raw:
            port = int(port_raw)
        else:
            port = 993 if use_ssl else 143

        folders_raw = (os.getenv("IMAP_FOLDER") or "INBOX").strip()
        folders = tuple(f.strip() for f in folders_raw.split(",") if f.strip()) or ("INBOX",)
        mark_seen = _env_flag("IMAP_MARK_SEEN", default=False)

        address, match_recipient, resolved_mode = cls.build_address(
            user=user,
            first_name=first_name,
            last_name=last_name,
            base_address=base_address,
            mode=os.getenv("IMAP_ADDRESS_MODE") or "",
            catchall_domain=os.getenv("IMAP_CATCHALL_DOMAIN") or "",
        )

        inbox = cls(
            address,
            host=host,
            port=port,
            user=user,
            password=password,
            use_ssl=use_ssl,
            folders=folders,
            match_recipient=match_recipient,
            mark_seen=mark_seen,
        )
        try:
            inbox._capture_baseline()
        except Exception:
            inbox.close()
            raise
        logger.info(
            "IMAP inbox ready: address=%s host=%s:%d folders=%s mode=%s",
            inbox.address,
            host,
            port,
            ",".join(inbox._folders),
            resolved_mode,
        )
        return inbox

    @classmethod
    def from_credentials(
        cls,
        *,
        email_address: str,
        password: str,
        host: str = "",
        port: Optional[int] = None,
        use_ssl: bool = True,
        user: str = "",
        folders: Optional[Sequence[str]] = None,
        mark_seen: Optional[bool] = None,
        conn_factory: Optional[Callable[[], object]] = None,
    ) -> "ImapInbox":
        """Открыть ImapInbox по явно переданным данным пользователя и сразу проверить вход."""
        address = (email_address or "").strip().lower()
        if "@" not in address:
            raise ValueError("Некорректный email-адрес")
        imap_password = (password or "").strip()
        if not imap_password:
            raise ValueError("IMAP-пароль не указан")
        imap_user = (user or "").strip() or _base_email_address(address)
        imap_host = (host or "").strip() or _infer_imap_host(imap_user) or _infer_imap_host(address)
        if not imap_host:
            raise ValueError(
                "Не удалось определить IMAP-сервер по домену; укажите хост (например, mail.domain.com)"
            )
        imap_port = int(port) if port else (993 if use_ssl else 143)
        resolved_folders = (
            tuple(f.strip() for f in folders if f and f.strip())
            if folders
            else _default_imap_folders(imap_user, imap_host)
        )
        resolved_mark_seen = (
            _env_flag("IMAP_MARK_SEEN", default=False)
            if mark_seen is None
            else bool(mark_seen)
        )
        # Если указан +tag или catch-all адрес (отличается от логина), фильтруем по получателю.
        match_recipient = ("+" in address.split("@", 1)[0]) or (address != imap_user.lower())
        inbox = cls(
            address,
            host=imap_host,
            port=imap_port,
            user=imap_user,
            password=imap_password,
            use_ssl=use_ssl,
            folders=resolved_folders,
            match_recipient=match_recipient,
            mark_seen=resolved_mark_seen,
            conn_factory=conn_factory,
        )
        try:
            inbox._capture_baseline()
        except Exception:
            inbox.close()
            raise
        logger.info(
            "IMAP inbox ready (user): address=%s host=%s:%d folders=%s",
            inbox.address,
            imap_host,
            imap_port,
            ",".join(inbox._folders),
        )
        return inbox

    def _connect(self):
        if self._conn_factory is not None:
            conn = self._conn_factory()
            self._conn = conn
            return conn
        if self._use_ssl:
            ctx = ssl.create_default_context()
            conn = imaplib.IMAP4_SSL(
                self._host,
                self._port,
                ssl_context=ctx,
                timeout=self._timeout,
            )
        else:
            conn = imaplib.IMAP4(self._host, self._port, timeout=self._timeout)
            caps = getattr(conn, "capabilities", ()) or ()
            if any(str(c).upper() == "STARTTLS" for c in caps):
                conn.starttls(ssl_context=ssl.create_default_context())
        conn.login(self._user, self._password)
        self._conn = conn
        return conn

    def _ensure_connection(self):
        if self._conn is not None:
            try:
                status, _ = self._conn.noop()
                if status == "OK":
                    return self._conn
            except Exception:
                pass
            self.close()
        return self._connect()

    def _select_folder(self, conn, folder: str) -> bool:
        status, _ = conn.select(_quote_imap_folder(folder), readonly=not self._mark_seen)
        return status == "OK"

    def _capture_baseline(self) -> None:
        """Запомнить максимальный UID в каждой папке до старта верификации, чтобы игнорировать старые письма."""
        conn = self._ensure_connection()
        for folder in self._folders:
            if not self._select_folder(conn, folder):
                logger.warning("IMAP folder %s could not be selected; skipping baseline", folder)
                self._last_uid[folder] = 0
                continue
            status, data = conn.uid("SEARCH", None, "ALL")
            uids = _parse_uid_list(data) if status == "OK" else []
            self._last_uid[folder] = max(uids) if uids else 0

    def _messages(self) -> List[Dict]:
        conn = self._ensure_connection()
        messages: List[Dict] = []
        fetch_spec = "(RFC822)" if self._mark_seen else "(BODY.PEEK[])"
        target_address = self.address.strip().lower()
        try:
            for folder in self._folders:
                if not self._select_folder(conn, folder):
                    continue
                last_uid = self._last_uid.get(folder, 0)
                if last_uid > 0:
                    status, data = conn.uid("SEARCH", None, f"UID {last_uid + 1}:*")
                else:
                    status, data = conn.uid("SEARCH", None, "ALL")
                if status != "OK":
                    continue
                uids = [
                    uid
                    for uid in _parse_uid_list(data)
                    if uid > last_uid and uid not in self._seen_uids.setdefault(folder, set())
                ]
                for uid in uids:
                    self._seen_uids[folder].add(uid)
                    if uid > self._last_uid.get(folder, 0):
                        self._last_uid[folder] = uid
                    f_status, f_data = conn.uid("FETCH", str(uid), fetch_spec)
                    if f_status != "OK" or not f_data:
                        continue
                    raw_bytes = None
                    for item in f_data:
                        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                            raw_bytes = bytes(item[1])
                            break
                    if not raw_bytes:
                        continue
                    msg = email.message_from_bytes(raw_bytes)
                    if self._match_recipient:
                        recipients = _extract_recipient_addresses(msg)
                        if recipients and target_address not in recipients:
                            continue
                    sender = _decode_mime_header(msg.get("From"))
                    subject = _decode_mime_header(msg.get("Subject"))
                    body = _extract_message_body(msg)
                    logger.info(
                        "IMAP inbox message from %s: %s (folder=%s)",
                        sender,
                        subject,
                        folder,
                    )
                    messages.append(
                        {"sender": sender, "subject": subject, "body": body}
                    )
        except Exception:
            # Сбрасываем соединение, чтобы следующая итерация wait_for_token переподключилась чисто.
            self.close()
            raise
        return messages

    def close(self) -> None:
        conn = self._conn
        self._conn = None
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def create_inbox(
    first_name: str = "", last_name: str = "", provider: Optional[str] = None
) -> Optional[TempInbox]:
    """Create a disposable or IMAP inbox, or return None when disabled or unavailable."""
    if not is_enabled():
        return None
    name = (provider or provider_name()).strip().lower()
    if name == "imap":
        try:
            return ImapInbox.create(first_name, last_name)
        except Exception as exc:
            logger.error("IMAP inbox failed: %s", exc)
            if not _env_flag("TEMP_EMAIL_IMAP_FALLBACK", default=False):
                return None
            order = list(DISPOSABLE_PROVIDERS)
    else:
        order = [name] + [candidate for candidate in DISPOSABLE_PROVIDERS if candidate != name]
    for candidate in order:
        try:
            if candidate == "mailtm":
                return MailTmInbox.create(
                    first_name, last_name, api_base=MAILTM_API, provider_label="mailtm"
                )
            if candidate == "mailgw":
                return MailTmInbox.create(
                    first_name, last_name, api_base=MAILGW_API, provider_label="mailgw"
                )
            return GuerrillaMailInbox.create(first_name, last_name)
        except Exception as exc:
            logger.warning("Temporary inbox (%s) failed: %s", candidate, exc)
    return None
