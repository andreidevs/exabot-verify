"""Base SheerID Verifier - Shared logic for all verification modules."""
import json
import logging
import os
import random
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import httpx

from utils import proxy_pool, sheerid_headers, temp_email
from utils.sheerid_headers import BrowserProfile
from utils.captcha_solver import CaptchaSolver
from utils.verification_progress import report

logger = logging.getLogger(__name__)

_API_FALLBACK_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)


def _api_attempt_user_agent() -> str:
    """Windows Chrome UA for API-only attempts with no open browser.

    An empty ``user-agent`` next to a filled ``sec-ch-ua-platform`` is itself
    a fraud signal; the fallback keeps the wire identity coherent until a real
    browser supplies its own UA.
    """
    try:
        from . import sheerid_browser

        return sheerid_browser._windows_ua(sheerid_browser.CHROME_FALLBACK_VERSION)
    except Exception:
        return _API_FALLBACK_USER_AGENT


def _api_client_hints(user_agent: str) -> str:
    """Build a ``sec-ch-ua`` value matching the Chrome major version in *user_agent*."""
    import re

    match = re.search(r"Chrome/(\d+)", user_agent or "")
    major = match.group(1) if match else "136"
    return f'"Not.A/Brand";v="99", "Chromium";v="{major}", "Google Chrome";v="{major}"'


def _platform_from_ua(user_agent: str) -> str:
    """Map a User-Agent string to its sec-ch-ua-platform value."""
    ua = user_agent or ""
    if "Android" in ua:
        return "Android"
    if "Mac" in ua:
        return "macOS"
    if "Linux" in ua or "X11" in ua:
        return "Linux"
    return "Windows"


class _PrivacyFilter(logging.Filter):
    """Redact sensitive identifiers in log output unless LOG_SENSITIVE_DATA."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            import config as _config

            if getattr(_config, "LOG_SENSITIVE_DATA", False):
                return True
        except Exception:
            pass
        try:
            import re

            msg = record.getMessage()
            # verificationId / session_id / nonce / trace_id (hex)
            msg = re.sub(r"\b[a-f0-9]{20,}\b", "********", msg)
            msg = re.sub(r"(?i)(emailToken=)[A-Za-z0-9_-]+", r"\1******", msg)
            # Не маскируем версию браузера вида Chrome/136.0.7103.25, только реальные IPv4.
            msg = re.sub(r"(?<![/\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", "***.***.***.***", msg)
            record.msg = msg
            record.args = ()
        except Exception:
            pass
        return True


logger.addFilter(_PrivacyFilter())

def human_pause(a, b):
    """Pause for an uneven amount of time between ``a`` and ``b``.

    Values larger than 10 are treated as milliseconds.
    """
    import time as _t
    import random as _r
    lo, hi = (a, b) if a <= 10 and b <= 10 else (a / 1000.0, b / 1000.0)
    if lo > hi:
        lo, hi = hi, lo
    _t.sleep(_r.triangular(lo, hi, (lo + hi) / 2.0))


class SheerIDStepError(Exception):
    """A SheerID step failed, keeping the evidence needed to explain why.

    The HTTP status, ``errorIds``, ``currentStep`` and ``systemErrorMessage``
    of the response are stored so a failure can be reported (and logged)
    instead of being replaced by a generic message such as "Failed to obtain
    upload URL".
    """

    def __init__(
        self,
        message: str,
        *,
        step: str = "",
        http_status: Optional[int] = None,
        error_ids: Optional[Sequence[str]] = None,
        current_step: Optional[str] = None,
        system_error_message: Optional[str] = None,
        body_excerpt: str = "",
    ):
        super().__init__(message)
        self.step = step
        self.http_status = http_status
        self.error_ids = [str(error_id) for error_id in (error_ids or []) if error_id]
        self.current_step = current_step
        self.system_error_message = system_error_message
        self.body_excerpt = body_excerpt

    def to_dict(self) -> Dict:
        """Return a JSON-friendly description for logs and user messages."""
        return {
            "step": self.step,
            "http_status": self.http_status,
            "error_ids": self.error_ids,
            "current_step": self.current_step,
            "system_error_message": self.system_error_message,
            "body_excerpt": self.body_excerpt,
        }


class BaseSheerIDVerifier:
    """Base class for SheerID verification across all service modules."""

    # FileUploadDescriptor: fileSize has a documented minimum of 1 byte and a
    # maximum of 10 MB. MIME types below are the document types SheerID accepts
    # for document review.
    MAX_UPLOAD_BYTES = 10_000_000
    SUPPORTED_UPLOAD_MIME_TYPES = ("image/png", "image/jpeg", "application/pdf")
    EXIT_IP_CHECK_TTL_SECONDS = 60.0
    DEFAULT_PREFLIGHT_MAX_ATTEMPTS = 8
    # Стоп-слова в названии ASN/провайдера: хостинги, облака, VPN и бизнес-диапазоны (например Verizon Business).
    BLOCKED_ORG_KEYWORDS = (
        "amazon", "aws", "google", "microsoft", "azure", "digitalocean",
        "linode", "akamai", "ovh", "hetzner", "cloudflare", "vultr",
        "oracle", "alibaba", "choopa", "cogent", "hurricane electric",
        "leaseweb", "contabo", "datacamp", "m247", "psychz", "hosting",
        "datacenter", "data center", "colocation", "colo", "cloud",
        "vps", "vpn", "proxy", "dedicated",
        "business", "commercial", "corporate", "wholesale", "transit",
        "backbone",
    )

    def __init__(
        self,
        verification_id: Optional[str] = None,
        program_id: Optional[str] = None,
        base_url: str = "https://services.sheerid.com",
        my_sheerid_url: str = "https://my.sheerid.com",
        timeout: float = 30.0,
        captcha_solver: Optional[CaptchaSolver] = None,
        proxy: Optional[str] = None,
    ):
        import inspect

        try:
            _caller = inspect.stack()[1].function
        except Exception:
            _caller = "?"
        logger.info("SheerIDVerifier created in %s", _caller)
        self.verification_id = verification_id
        # Set when a dead/expired verification is replaced by a fresh one, so
        # the handler can store and show the new id instead of the old link.
        self.previous_verification_id: Optional[str] = None
        self.session_replacement_reason: Optional[str] = None
        self.program_id = program_id
        self.base_url = base_url
        self.my_sheerid_url = my_sheerid_url
        self._client_timeout = timeout
        if proxy is None:
            proxy = os.getenv("SHEERID_PROXY", "")
            if not proxy:
                try:
                    import config as _config

                    proxy = getattr(_config, "SHEERID_PROXY", "") or ""
                except Exception:
                    proxy = ""
        self.proxy = (proxy or "").strip()
        # Храним базовый URL прокси без суффиксов сессии/гео для корректной пересборки на повторах.
        self._proxy_base = self.proxy
        self._fixed_proxy = bool(self.proxy)
        # Free, open-source proxy pool: used only when no fixed proxy is set.
        # Rotation happens between attempts, inside _new_attempt.
        self._proxy_pool_enabled = (not self._fixed_proxy) and proxy_pool.is_enabled()
        self._http_client = None
        self.profile = None
        self.attempt_no = 0
        self._display_url = None
        if program_id and verification_id:
            self._display_url = (
                f"{base_url}/verify/{program_id}/?verificationId={verification_id}"
            )
        self._browser = None
        self._browser_ua = ""
        self.session_id = None
        self.lock_session = False
        self.exit_ip = None
        self._last_exit_ip_check_ts = 0.0
        self.exit_country = None
        self.exit_org = None
        self.exit_asn = None
        self.timezone = None
        self.turnstile_ip = None
        self.ua_consistency_hash = None
        self.creation_mode = "reused"
        self.attempt_log = {}
        self.burned = False
        self._burned_ids = set()
        self.warmup_done = False
        # True once open_browser ran. A browser-checked step must then go out
        # from the page: the HTTP client has a different User-Agent and no
        # browser cookie, and SheerID answers that with fraudRulesReject.
        self._browser_required = False
        self.captcha_token: Optional[str] = None
        self.captcha_solver = captcha_solver
        self._closed = False
        # Whether the current token came from the user (manual) or a solver
        self._manual_captcha_token = False
        self._solve_attempted = False
        self._captcha_submission_started = False
        self._solver_state = {}
        # Updated from the actual SheerID response, never from the solver
        self._captcha_accepted_by_sheerid: Optional[bool] = None
        # Whether the most recent SheerID response rejected the CAPTCHA token.
        # A solver returning a token does not clear this: only SheerID accepting
        # the step does.
        self._captcha_rejected = False
        self._rejection_details = {}
        # Disposable inbox that receives SheerID's email-loop message. It is the
        # only way to finish that step: the generated school address has no
        # mailbox and SheerID refuses to cancel the loop.
        self.inbox: Optional[temp_email.TempInbox] = None
        # True once this run submitted the personal info. Only then can the
        # inbox hold the message, because the mail goes to the address that was
        # just submitted.
        self._email_submitted_now = False
        # Optional source of the emailed code. When set, the bot asks its user
        # for the code instead of reading a disposable inbox, so a real school
        # mailbox the user owns can finish the step.
        self.email_token_provider: Optional[Callable[[], Optional[str]]] = None
        # True when the link was already at the email step before this run
        # submitted anything. SheerID then does not mail the new address: the
        # code went to the earlier address, so a new one must be asked for.
        self.email_loop_preexisting = False
        # The address the loop's code was sent to, when SheerID reports it.
        self.email_loop_address = ""
        self._attempt_verification_id = None
        self._attempt_start_ua = ""
        self._expected_step = None
        self._state_check_consumed = False
        self._checked_step = None
        self._checked_step_ts = 0.0
        # Start the first attempt automatically so _send_request never raises
        # "No open attempt" when a caller forgets to call _new_attempt.
        self._new_attempt()

    def attach_browser(self, browser) -> None:
        """Adopt an already-open browser so step POSTs run from its page.

        Identity, proxy and HTTP client are aligned with the browser, so every
        request leaves from the same User-Agent, cookies and exit IP. The
        caller keeps ownership of the browser: call detach_browser() before
        the verifier's close() when the browser outlives this attempt.
        """
        import hashlib
        import re
        import secrets

        self._browser = browser
        identity = browser.read_identity()
        nonce = secrets.token_hex(16)
        trace_id = hashlib.sha256(nonce.encode() + b"trace").hexdigest()[:32]
        self.profile = BrowserProfile(
            user_agent=identity["user_agent"],
            accept_language=identity["accept_language"],
            sec_ch_ua=identity["sec_ch_ua"],
            sec_ch_ua_platform=identity["sec_ch_ua_platform"],
            nonce=nonce,
            trace_id=trace_id,
        )
        self._browser_ua = identity["user_agent"]
        self._attempt_start_ua = identity["user_agent"]

        browser_proxy = str(getattr(browser, "proxy", "") or "")
        if browser_proxy and browser_proxy != self.proxy:
            self.proxy = browser_proxy
            self._proxy_base = browser_proxy
            match = re.search(r"-session-([A-Za-z0-9_]+)", browser_proxy)
            if match:
                self.session_id = match.group(1)
            if getattr(self, "_http_client", None) is not None:
                try:
                    self._http_client.close()
                except Exception:
                    pass
            client_kwargs = {"timeout": self._client_timeout}
            if self.proxy:
                client_kwargs["proxy"] = self.proxy
            self._http_client = httpx.Client(**client_kwargs)
            self._http_client_proxy = self.proxy
            logger.info(
                "Verifier adopted browser proxy (%s)",
                self._mask_proxy(self.proxy),
            )

    def detach_browser(self) -> None:
        """Release the adopted browser without closing it."""
        self._browser = None

    def open_browser(self, headless: bool = False) -> bool:
        """Open the real Chromium context for this verificationId, once.

        The verification is created inside the browser only: when no
        ``verification_id`` is known, the offer URL without an id is opened and
        SheerID creates the record itself. Chromium failures are raised, never
        swallowed, so the caller can stop before any credit is taken.
        """
        if self._browser is not None:
            return True
        import hashlib
        import secrets
        import uuid

        from . import sheerid_browser

        # Generate a sticky session id per attempt and build the proxy URL.
        if not getattr(self, "session_id", None):
            self.session_id = uuid.uuid4().hex
        if not hasattr(self, "target_state"):
            self.target_state = ""
        self._apply_session_proxy()

        # Decide creation mode from the incoming link.
        if self.verification_id:
            self.creation_mode = "reused"
            url = self._display_url or (
                f"{self.base_url}/verify/{self.program_id}/"
                f"?verificationId={self.verification_id}"
            )
        else:
            self.creation_mode = "created"
            url = f"{self.base_url}/verify/{self.program_id}/"

        # Предварительный отбор чистого домашнего US IP до запуска Chromium:
        # отбрасывает хостинги, облака и бизнес-диапазоны (например Verizon Business)
        # и запрашивает новую sticky-сессию прокси.
        try:
            locked = bool(getattr(self, "lock_session", False))
            max_attempts = 1 if locked else self._preflight_max_attempts()
            last_pre_error = None
            pre_ok = False
            for pre_attempt in range(max_attempts):
                if not locked and (pre_attempt > 0 or not getattr(self, "session_id", None)):
                    self.session_id = uuid.uuid4().hex
                self._apply_session_proxy()
                pre = self._fetch_ipinfo()
                if not isinstance(pre, dict):
                    last_pre_error = "no ipinfo response"
                    continue
                rejection = self._check_ipinfo_policy(pre)
                if rejection is None:
                    school_tz = sheerid_browser.timezone_for_state(
                        getattr(self, "target_state", "") or ""
                    )
                    if school_tz:
                        self.timezone = school_tz
                    elif not getattr(self, "timezone", None):
                        self.timezone = sheerid_browser.timezone_for_region(
                            pre.get("timezone") or ""
                        )
                    logger.info(
                        "Pre-open IP selected (attempt %d/%d): country=%s region=%s org=%s",
                        pre_attempt + 1,
                        max_attempts,
                        pre.get("country") or "",
                        pre.get("region") or "",
                        pre.get("org") or "",
                    )
                    pre_ok = True
                    break
                last_pre_error = rejection
                logger.warning(
                    "Pre-open IP rejected (attempt %d/%d: %s)%s",
                    pre_attempt + 1,
                    max_attempts,
                    last_pre_error,
                    " (locked session)" if locked else "; requesting new proxy session",
                )
            if not pre_ok and last_pre_error and last_pre_error != "no ipinfo response":
                raise RuntimeError(
                    f"preflight failed before browser after {max_attempts} attempts: {last_pre_error}"
                )
        except RuntimeError:
            raise
        except Exception as exc:
            logger.warning("Pre-open IP check skipped: %s", exc)

        browser = sheerid_browser.open_ctx(
            self.verification_id or "pending",
            url,
            headless=headless,
            proxy=self.proxy,
            timezone_id=getattr(self, "timezone", None),
        )
        browser.open()

        self._browser = browser
        try:
            # Считываем профиль браузера до preflight, чтобы attempt_log и ua_consistency_hash получили реальный UA.
            identity = browser.read_identity()
            nonce = secrets.token_hex(16)
            trace_id = hashlib.sha256(nonce.encode() + b"trace").hexdigest()[:32]
            self.profile = BrowserProfile(
                user_agent=identity["user_agent"],
                accept_language=identity["accept_language"],
                sec_ch_ua=identity["sec_ch_ua"],
                sec_ch_ua_platform=identity["sec_ch_ua_platform"],
                nonce=nonce,
                trace_id=trace_id,
            )
            self._browser_ua = self.profile.user_agent
            self._attempt_start_ua = self.profile.user_agent

            # Подтверждаем, что выходной IP из США и не принадлежит хостингу.
            self.preflight()

            # Прогреваем сессию на открытой странице верификации.
            try:
                browser.warm_up()
            except Exception as exc:
                logger.warning("Warm-up failed: %s", exc)
            self.warmup_done = True

            # Возвращаемся на offer URL, если прогрев или редирект увёл страницу на другой домен.
            if hasattr(browser, "ensure_origin"):
                browser.ensure_origin(url, fallback_url=url)
            if self.verification_id is None:
                try:
                    extracted = browser.extract_verification_id()
                except Exception:
                    extracted = None
                if extracted:
                    self.verification_id = extracted
                    if self._display_url is None:
                        self._display_url = (
                            f"{self.base_url}/verify/{self.program_id}/"
                            f"?verificationId={extracted}"
                        )
                    browser.verification_id = extracted
                    browser.url = self._display_url
                if self.verification_id is None:
                    raise RuntimeError("Could not extract verificationId from the page")

            if hasattr(browser, "_refresh_cookies"):
                browser._refresh_cookies()
        except Exception:
            self._browser = None
            try:
                browser.close()
            except Exception:
                pass
            raise

        self._browser = browser
        self._browser_required = True
        try:
            self._http_client.cookies.clear()
            for cookie in browser.cookies:
                self._http_client.cookies.set(
                    cookie.get("name", ""),
                    cookie.get("value", ""),
                    domain=cookie.get("domain", ""),
                    path=cookie.get("path", "/"),
                )
        except Exception as exc:
            logger.warning("Could not copy browser cookies to HTTP: %s", exc)
        logger.info(
            "Browser identity: navigator.userAgent=%s sec-ch-ua-platform=%s "
            "sec-ch-ua=%s cookies=%d verificationId=%s creation_mode=%s",
            self.profile.user_agent,
            self.profile.sec_ch_ua_platform,
            self.profile.sec_ch_ua,
            len(browser.cookies),
            self.verification_id,
            self.creation_mode,
        )
        # timezone from IP geo if available
        if getattr(self, "timezone", None) is None:
            self.timezone = browser.timezone_id
        return True

    def open_ctx(self, headless: bool = True) -> bool:
        """Alias for open_browser (the per-verification browser context)."""
        return self.open_browser(headless=headless)

    # Маппинг двухбуквенного кода штата США в формат Decodo (Smartproxy): us_<state_name>.
    DECODO_US_STATE_NAMES = {
        "al": "us_alabama", "ak": "us_alaska", "az": "us_arizona", "ar": "us_arkansas",
        "ca": "us_california", "co": "us_colorado", "ct": "us_connecticut", "de": "us_delaware",
        "fl": "us_florida", "ga": "us_georgia", "hi": "us_hawaii", "id": "us_idaho",
        "il": "us_illinois", "in": "us_indiana", "ia": "us_iowa", "ks": "us_kansas",
        "ky": "us_kentucky", "la": "us_louisiana", "me": "us_maine", "md": "us_maryland",
        "ma": "us_massachusetts", "mi": "us_michigan", "mn": "us_minnesota", "ms": "us_mississippi",
        "mo": "us_missouri", "mt": "us_montana", "ne": "us_nebraska", "nv": "us_nevada",
        "nh": "us_new_hampshire", "nj": "us_new_jersey", "nm": "us_new_mexico", "ny": "us_new_york",
        "nc": "us_north_carolina", "nd": "us_north_dakota", "oh": "us_ohio", "ok": "us_oklahoma",
        "or": "us_oregon", "pa": "us_pennsylvania", "ri": "us_rhode_island", "sc": "us_south_carolina",
        "sd": "us_south_dakota", "tn": "us_tennessee", "tx": "us_texas", "ut": "us_utah",
        "vt": "us_vermont", "va": "us_virginia", "wa": "us_washington", "wv": "us_west_virginia",
        "wi": "us_wisconsin", "wy": "us_wyoming", "dc": "us_district_of_columbia",
    }

    def set_target_state(self, state: str) -> None:
        """Задать штат США для таргетинга прокси и часового пояса браузера."""
        from . import sheerid_browser

        # При закреплённой пользовательской сессии (/createsession) не перебиваем штат и таймзону.
        if getattr(self, "lock_session", False):
            return

        new_state = (state or "").strip().lower()[:2]
        prev_state = getattr(self, "target_state", "")
        self.target_state = new_state
        school_tz = sheerid_browser.timezone_for_state(new_state)
        if school_tz:
            self.timezone = school_tz
        # Не меняем прокси у httpx после запуска Chromium, иначе они разойдутся по IP.
        if (
            getattr(self, "session_id", None)
            and getattr(self, "_browser", None) is None
            and (new_state != prev_state or not getattr(self, "_http_client_proxy", None))
        ):
            self._apply_session_proxy()

    def _apply_session_proxy(self) -> None:
        """Inject session_id and US geo targeting into the proxy URL."""
        import uuid

        if not getattr(self, "session_id", None):
            self.session_id = uuid.uuid4().hex
        base = getattr(self, "_proxy_base", None) or self.proxy
        if not base:
            # Fall back to env/config proxy.
            base = os.getenv("SHEERID_PROXY", "") or ""
            if not base:
                try:
                    import config as _config

                    base = getattr(_config, "SHEERID_PROXY", "") or ""
                except Exception:
                    base = ""
            if base:
                self._proxy_base = base
        if not base:
            self.proxy = ""
            return
        # Bright Data style: append session + geo to the username.
        if "brd.superproxy.io" in base or "brd-customer" in base:
            if "://" in base:
                scheme, rest = base.split("://", 1)
            else:
                scheme, rest = "http", base
            if "@" in rest:
                auth, host = rest.rsplit("@", 1)
                if ":" in auth:
                    username, password = auth.split(":", 1)
                else:
                    username, password = auth, ""
                # Удаляем прежние суффиксы, чтобы на ретраях подставился новый session_id.
                for suffix in ("-session-", "-country-", "-state-"):
                    idx = username.find(suffix)
                    if idx != -1:
                        username = username[:idx]
                username = f"{username}-session-{self.session_id}-country-us"
                # Таргетинг по штату в Bright Data доступен только для residential/mobile;
                # для ISP/datacenter/static зон суффикс -state- даёт HTTP 407.
                zone = ""
                if "-zone-" in username:
                    zone = username.split("-zone-", 1)[1].split("-", 1)[0]
                zone_l = zone.lower()
                isp_like = any(
                    k in zone_l for k in ("isp", "dc", "datacenter", "static")
                )
                state = (getattr(self, "target_state", "") or "ny").lower()
                if not isp_like and state:
                    username = f"{username}-state-{state}"
                auth = f"{username}:{password}" if password else username
                base = f"{scheme}://{auth}@{host}"
        # Decodo (Smartproxy) gate endpoint: user-<name>-country-us-session-<id>-sessionduration-10.
        elif "gate.decodo.com" in base:
            import re as _re

            if "://" in base:
                scheme, rest = base.split("://", 1)
            else:
                scheme, rest = "http", base
            if "@" in rest:
                auth, host = rest.rsplit("@", 1)
                if ":" in auth:
                    username, password = auth.split(":", 1)
                else:
                    username, password = auth, ""
                session_token = self.session_id[:16]
                if not username.startswith("user-"):
                    username = f"user-{username}"
                if "-country-" not in username:
                    username = f"{username}-country-us"
                if "-session-" in username:
                    username = _re.sub(
                        r"-session-[A-Za-z0-9_]+",
                        f"-session-{session_token}",
                        username,
                    )
                else:
                    username = f"{username}-session-{session_token}"
                if "-sessionduration-" not in username:
                    username = f"{username}-sessionduration-10"
                state_code = (getattr(self, "target_state", "") or "").lower()
                decodo_state = self.DECODO_US_STATE_NAMES.get(state_code, "")
                if decodo_state:
                    if "-state-" in username:
                        username = _re.sub(
                            r"-state-[A-Za-z0-9_]+",
                            f"-state-{decodo_state}",
                            username,
                        )
                    else:
                        username = f"{username}-state-{decodo_state}"
                elif "-state-" in username:
                    username = _re.sub(r"-state-[A-Za-z0-9_]+", "", username)
                auth = f"{username}:{password}" if password else username
                base = f"{scheme}://{auth}@{host}"
        self.proxy = base
        if (
            getattr(self, "_http_client", None) is not None
            and getattr(self, "_http_client_proxy", None) != self.proxy
        ):
            self._rebuild_http_client()

    def _rebuild_http_client(self) -> None:
        """Recreate the httpx client so it uses the updated self.proxy."""
        if getattr(self, "_http_client", None) is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
        client_kwargs = {"timeout": getattr(self, "_client_timeout", 30.0)}
        if self.proxy:
            client_kwargs["proxy"] = self.proxy
        self._http_client = httpx.Client(**client_kwargs)
        self._http_client_proxy = self.proxy
        self._closed = False

    def _preflight_max_attempts(self) -> int:
        raw = (os.getenv("PROXY_PREFLIGHT_MAX_ATTEMPTS") or "").strip()
        if raw:
            try:
                val = int(raw)
                return max(1, min(val, 20))
            except ValueError:
                pass
        return self.DEFAULT_PREFLIGHT_MAX_ATTEMPTS

    def _check_ipinfo_policy(self, ipinfo: dict) -> Optional[str]:
        """Проверить выходной IP на страну US, отсутствие бизнес/хостинг ASN и опциональные фильтры."""
        country = str(ipinfo.get("country") or "").strip().upper()
        org = str(ipinfo.get("org") or "").strip()
        region = str(ipinfo.get("region") or "").strip()
        org_l = org.lower()

        if country != "US":
            return f"country={country} org={org}"

        extra_blocked = [
            item.strip().lower()
            for item in (os.getenv("PROXY_BLOCKED_ORG_KEYWORDS") or "").split(",")
            if item.strip()
        ]
        for kw in (*self.BLOCKED_ORG_KEYWORDS, *extra_blocked):
            if kw in org_l:
                return f"blocked_org={kw} country={country} org={org}"

        allowed = [
            item.strip().lower()
            for item in (os.getenv("PROXY_ALLOWED_ORG_KEYWORDS") or "").split(",")
            if item.strip()
        ]
        if allowed and not any(kw in org_l for kw in allowed):
            return f"org_not_allowed country={country} org={org}"

        strict_state = (os.getenv("PROXY_STRICT_STATE") or "").strip().lower() in (
            "1", "true", "yes", "on",
        )
        target_state = (getattr(self, "target_state", "") or "").strip().lower()
        if strict_state and target_state and region:
            expected_slug = self.DECODO_US_STATE_NAMES.get(target_state, "")
            expected_name = expected_slug.removeprefix("us_").replace("_", " ")
            if expected_name and region.lower() != expected_name:
                return f"region_mismatch={region} want={expected_name} org={org}"

        return None

    def preflight(self) -> bool:
        """Confirm the exit IP is US and passes ASN/ISP filters.

        Retries with a new session_id when the browser is not open yet.
        """
        import json as _json

        last_error = None
        browser_open = getattr(self, "_browser", None) is not None
        max_attempts = 3 if browser_open else self._preflight_max_attempts()
        for attempt in range(max_attempts):
            # Меняем прокси-сессию на повторе только если Chromium ещё не запущен,
            # иначе httpx и браузер разойдутся по разным выходным IP.
            if attempt > 0 and not browser_open:
                import uuid

                self.session_id = uuid.uuid4().hex
                self._apply_session_proxy()
            ipinfo = self._fetch_ipinfo()
            if not isinstance(ipinfo, dict):
                last_error = "no ipinfo response"
                continue
            country = str(ipinfo.get("country") or "")
            org = str(ipinfo.get("org") or "")
            ip = str(ipinfo.get("ip") or "")
            rejection = self._check_ipinfo_policy(ipinfo)
            if rejection is None:
                self.exit_ip = ip
                self._last_exit_ip_check_ts = time.monotonic()
                self.exit_country = country
                self.exit_org = org
                self.exit_asn = org
                # Сохраняем уже заданный часовой пояс браузера/школы; из ipinfo берём только если не задан.
                tz = ipinfo.get("timezone") or ""
                from . import sheerid_browser

                browser_tz = getattr(getattr(self, "_browser", None), "timezone_id", None)
                if browser_tz:
                    self.timezone = browser_tz
                elif not getattr(self, "timezone", None):
                    self.timezone = sheerid_browser.timezone_for_region(tz)
                logger.info(
                    "preflight ok: ip=%s country=%s org=%s session=%s",
                    ip,
                    country,
                    org,
                    self.session_id,
                )
                try:
                    logger.info(
                        "attempt_measurement=%s",
                        _json.dumps(
                            {
                                "exit_ip": ip,
                                "asn": org,
                                "country": country,
                                "session_id": self.session_id,
                                "ua": getattr(self.profile, "user_agent", ""),
                                "viewport": getattr(
                                    getattr(self, "_browser", None), "viewport", None
                                ),
                                "timezone": self.timezone,
                                "creation_mode": self.creation_mode,
                            }
                        ),
                    )
                except Exception:
                    pass
                import hashlib as _h
                self.ua_consistency_hash = _h.sha256((getattr(self.profile, "user_agent", "") or "").encode()).hexdigest()[:16]
                self.attempt_log = {
                    "exit_ip": ip,
                    "ua_consistency_hash": self.ua_consistency_hash,
                    "asn": org,
                    "country": country,
                    "ua": getattr(self.profile, "user_agent", ""),
                    "viewport": getattr(
                        getattr(self, "_browser", None), "viewport", None
                    ),
                    "timezone": self.timezone,
                    "creation_mode": self.creation_mode,
                    "session_id": self.session_id,
                }
                return True
            last_error = rejection
            if browser_open:
                logger.warning("preflight failed with open browser (%s); aborting", last_error)
                break
            logger.warning("preflight failed (%s); retrying", last_error)
        raise RuntimeError(f"preflight failed after {max_attempts} attempts: {last_error}")

    def _fetch_ipinfo(self) -> Optional[dict]:
        import json as _j

        ipinfo_token = (os.getenv("IPINFO_TOKEN") or "").strip()
        ipinfo_url = (
            f"https://ipinfo.io/json?token={ipinfo_token}"
            if ipinfo_token
            else "https://ipinfo.io/json"
        )
        providers = (
            ("ipinfo", ipinfo_url),
            ("ipwhois", "https://ipwho.is/"),
            (
                "ipapi",
                "http://ip-api.com/json/?fields=status,countryCode,regionName,org,isp,as,timezone,query",
            ),
        )

        def _normalize(provider: str, data: dict) -> Optional[dict]:
            if not isinstance(data, dict):
                return None
            if provider == "ipinfo":
                if data.get("error") or not data.get("country"):
                    return None
                return {
                    "ip": str(data.get("ip") or ""),
                    "country": str(data.get("country") or ""),
                    "region": str(data.get("region") or ""),
                    "org": str(data.get("org") or ""),
                    "timezone": str(data.get("timezone") or ""),
                }
            if provider == "ipwhois":
                if data.get("success") is not True or not data.get("country_code"):
                    return None
                conn = data.get("connection") or {}
                asn = conn.get("asn")
                org = conn.get("org") or conn.get("isp") or ""
                org_str = f"AS{asn} {org}".strip() if asn else str(org)
                tz_obj = data.get("timezone")
                tz_str = (
                    tz_obj.get("id", "")
                    if isinstance(tz_obj, dict)
                    else str(tz_obj or "")
                )
                return {
                    "ip": str(data.get("ip") or ""),
                    "country": str(data.get("country_code") or ""),
                    "region": str(data.get("region") or ""),
                    "org": org_str,
                    "timezone": tz_str,
                }
            if provider == "ipapi":
                if data.get("status") != "success" or not data.get("countryCode"):
                    return None
                org_str = str(
                    data.get("as") or data.get("org") or data.get("isp") or ""
                )
                return {
                    "ip": str(data.get("query") or ""),
                    "country": str(data.get("countryCode") or ""),
                    "region": str(data.get("regionName") or ""),
                    "org": org_str,
                    "timezone": str(data.get("timezone") or ""),
                }
            return None

        def _fetch_via_browser(url: str) -> Optional[dict]:
            browser = getattr(self, "_browser", None)
            for attr in ("_context", "context"):
                ctx = getattr(browser, attr, None) if browser is not None else None
                if ctx is not None and getattr(ctx, "request", None) is not None:
                    resp = ctx.request.get(url, timeout=15000)
                    status = getattr(resp, "status", 200)
                    if status != 200:
                        logger.warning(
                            "ipinfo via browser returned status %s for %s",
                            status,
                            url.split("?")[0],
                        )
                        return None
                    try:
                        return resp.json()
                    except Exception:
                        return _j.loads(resp.text())
            return None

        for provider, url in providers:
            # Try browser context first when open.
            if getattr(self, "_browser", None) is not None:
                try:
                    raw = _fetch_via_browser(url)
                    normalized = _normalize(provider, raw)
                    if normalized is not None:
                        return normalized
                except Exception as exc:
                    logger.warning(
                        "ipinfo (%s) via browser failed: %s", provider, exc
                    )
            # Fallback to http client.
            try:
                resp = self.http_client.get(url, timeout=15.0)
                if resp.status_code != 200:
                    logger.warning(
                        "ipinfo (%s) via http returned status %s",
                        provider,
                        resp.status_code,
                    )
                    continue
                normalized = _normalize(provider, resp.json())
                if normalized is not None:
                    return normalized
            except Exception as exc:
                logger.warning("ipinfo (%s) via http failed: %s", provider, exc)
        return None

    def check_exit_ip_stable(self, force: bool = False) -> bool:
        """Вернуть False, если выходной IP изменился; для частых запросов используется кеш по TTL."""
        if not getattr(self, "exit_ip", None):
            return True
        now = time.monotonic()
        last_check = getattr(self, "_last_exit_ip_check_ts", 0.0) or 0.0
        if not force and last_check and (now - last_check) < self.EXIT_IP_CHECK_TTL_SECONDS:
            return True
        info = self._fetch_ipinfo()
        if isinstance(info, dict):
            ip = info.get("ip")
            if ip and ip != self.exit_ip:
                logger.error(
                    "exit IP changed: %s -> %s (aborting)", self.exit_ip, ip
                )
                return False
            self._last_exit_ip_check_ts = time.monotonic()
        return True

    def _new_attempt(
        self, caller: Optional[str] = None, force: bool = False
    ) -> None:
        """Create one fresh attempt: profile, proxy, http client, attempt number.

        This is the only place a BrowserProfile and an httpx client are built.

        The call is idempotent: when a profile already exists for the current
        ``verification_id`` and ``force`` is False, the existing identity is
        reused and nothing is rebuilt. ``force=True`` always burns the old
        identity and builds a new one.
        """
        import hashlib
        import inspect

        if caller is None:
            try:
                caller = inspect.stack()[1].function
            except Exception:
                caller = "?"

        # Idempotency: reuse the existing identity when nothing changed.
        if (
            not force
            and getattr(self, "profile", None) is not None
            and getattr(self, "_attempt_verification_id", None) == self.verification_id
        ):
            logger.info(
                "reusing identity: ua=%s verificationId=%s",
                self.profile.user_agent,
                self.verification_id,
            )
            return

        # Anything else burns the old identity and builds a new one.
        logger.info("forced new identity: verificationId=%s", self.verification_id)
        import uuid
        self.session_id = uuid.uuid4().hex
        self.exit_ip = None
        self._last_exit_ip_check_ts = 0.0
        self._checked_step = None
        self._checked_step_ts = 0.0
        self.creation_mode = "reused" if self.verification_id else "created"

        # Rotate the free proxy between attempts only.
        if self._proxy_pool_enabled and not self._fixed_proxy:
            new_proxy = proxy_pool.next_proxy()
            if new_proxy:
                self.proxy = new_proxy
                self._proxy_base = new_proxy
        if not getattr(self, "_proxy_base", None):
            self._proxy_base = self.proxy
        # Apply sticky session + geo to the proxy before building the client.
        self._apply_session_proxy()
        # Rebuild the HTTP client for this attempt.
        if getattr(self, "_http_client", None) is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
        client_kwargs = {"timeout": self._client_timeout}
        if self.proxy:
            client_kwargs["proxy"] = self.proxy
            logger.info(
                "SheerID HTTP proxy enabled (%s)", self._mask_proxy(self.proxy)
            )
        self._http_client = httpx.Client(**client_kwargs)
        self._http_client_proxy = self.proxy
        self._closed = False
        import secrets

        # Build the rest of the identity. The User-Agent comes from the real
        # browser when one is open; the browser also supplies its cookies.
        # API-only attempts (no open browser) fall back to a coherent Windows
        # Chrome UA so the wire identity never sends an empty user-agent
        # next to a filled sec-ch-ua-platform.
        browser_ua = self._browser_ua or ""
        user_agent = browser_ua or _api_attempt_user_agent()
        platform = _platform_from_ua(user_agent)
        prior_hints = getattr(getattr(self, "profile", None), "sec_ch_ua", "")
        sec_ch_ua = (prior_hints if browser_ua else "") or _api_client_hints(user_agent)
        accept_language = "en-US,en;q=0.9"
        nonce = secrets.token_hex(16)
        trace_id = hashlib.sha256(nonce.encode() + b"trace").hexdigest()[:32]
        self.profile = BrowserProfile(
            user_agent=user_agent,
            accept_language=accept_language,
            sec_ch_ua=sec_ch_ua,
            sec_ch_ua_platform=platform,
            nonce=nonce,
            trace_id=trace_id,
        )
        self.attempt_no = getattr(self, "attempt_no", 0) + 1
        logger.info(
            "_new_attempt called from %s: verificationId=%s proxy=%s",
            caller,
            self.verification_id,
            self._mask_proxy(self.proxy),
        )
        if self._display_url is None:
            self._display_url = self.base_url
        logger.info(
            "Attempt %d started: ua=%s platform=%s language=%s "
            "proxy=%s verificationId=%s nonce=%s",
            self.attempt_no,
            user_agent,
            platform,
            accept_language,
            self._mask_proxy(self.proxy),
            self.verification_id,
            nonce,
        )
        logger.info("Attempt identity User-Agent: %s", user_agent)
        self._attempt_verification_id = self.verification_id
        self._attempt_start_ua = user_agent

    @staticmethod
    def _self_check(*args, **kwargs) -> None:
        """Build one profile and compare build_headers output three times."""
        import hashlib

        profile = BrowserProfile(
            user_agent="",
            accept_language="en-US,en;q=0.9",
            sec_ch_ua="",
            sec_ch_ua_platform="",
            nonce="self-check",
            trace_id=hashlib.sha256(b"self-check" + b"trace").hexdigest()[:32],
        )
        extra = {"Content-Type": "application/json"}
        h1 = sheerid_headers.build_headers(profile, extra)
        h2 = sheerid_headers.build_headers(profile, extra)
        h3 = sheerid_headers.build_headers(profile, extra)
        # span_id is intentionally per-request, so only the stable part of the
        # headers (everything except the per-request trace fields) is compared.
        volatile = {"newrelic", "traceparent", "tracestate"}
        for h in (h1, h2, h3):
            for key in volatile:
                h.pop(key, None)
        if h1 != h2 or h1 != h3:
            raise RuntimeError(
                "build_headers is not deterministic for one profile"
            )

    @property
    def http_client(self) -> httpx.Client:
        """Get the HTTP client, raising if closed."""
        if self._closed:
            raise RuntimeError("Verifier has been closed")
        if getattr(self, "_http_client", None) is None:
            raise RuntimeError("Verifier has no open attempt")
        return self._http_client

    def set_captcha_token(self, token: str) -> None:
        """Set the CAPTCHA token (hCaptcha / Turnstile) required by SheerID 2026 API."""
        self.captcha_token = token
        self._manual_captcha_token = True
        self._captcha_accepted_by_sheerid = None
        logger.info("CAPTCHA token set manually (length=%d)", len(token))

    def resolve_captcha_page_url(self, metadata: Optional[Dict] = None) -> str:
        """Return the page URL the solver should use for this verification.

        Turnstile/hCaptcha tokens are bound to the page that produced them.
        Solving against the generic ``https://services.sheerid.com/verify/``
        while submitting a different verification URL is a common reason for
        ``invalidCaptchaToken``, so prefer the page URL actually sent to
        SheerID (``metadata.refererUrl``) and fall back to the configured
        solver URL.
        """
        if isinstance(metadata, dict):
            referer = metadata.get("refererUrl")
            if not referer and isinstance(metadata.get("metadata"), dict):
                referer = metadata["metadata"].get("refererUrl")
            if isinstance(referer, str) and referer.strip():
                return referer.strip()
        configured = getattr(self.captcha_solver, "page_url", "") or ""
        return configured.strip()

    def _auto_solve_captcha(self, page_url: Optional[str] = None) -> bool:
        """Attempt to automatically solve CAPTCHA using configured solving service.

        Returns True if a token was obtained and set.
        """
        if not self.captcha_solver or not self.captcha_solver.is_enabled():
            logger.warning(
                "Automatic CAPTCHA solving not configured. "
                "Set CAPTCHA_SERVICE (capsolver/2captcha/anticaptcha/capmonster), "
                "the matching API key and SHEERID_CAPTCHA_SITEKEY in .env"
            )
            return False

        if self.captcha_token:
            # Token already available, skip auto-solve
            return True

        if self._solve_attempted:
            return False
        self._solve_attempted = True
        logger.info("Attempting automatic CAPTCHA solving...")
        ua = getattr(self, "_browser_ua", None)
        if not ua and getattr(self, "profile", None) is not None:
            ua = getattr(self.profile, "user_agent", None)
        kwargs = {"page_url": page_url}
        try:
            import inspect
            sig = inspect.signature(self.captcha_solver.solve_hcaptcha)
            if "proxy" in sig.parameters:
                kwargs["proxy"] = getattr(self, "proxy", None)
            if "user_agent" in sig.parameters:
                kwargs["user_agent"] = ua
        except Exception:
            pass
        token = self.captcha_solver.solve_hcaptcha(**kwargs)
        self._solver_state = dict(getattr(self.captcha_solver, "last_solve", {}) or {})
        if self._solver_state.get("create_requests"):
            logger.info(
                "CapSolver attempt: create_requests=%s task_id=%s status=%s reported_cost=%s",
                self._solver_state["create_requests"], self._solver_state.get("task_id") or "unknown",
                self._solver_state.get("status"), self._solver_state.get("cost") or "unknown",
            )
        if token:
            report("CAPTCHA provider returned a token. SheerID has not validated it.")
            self.captcha_token = token
            self._manual_captcha_token = False
            logger.info(
                "Automatic CAPTCHA solving returned a token (%s, task_type=%s) "
                "- this only means the solver produced a token, NOT that SheerID "
                "accepted it",
                getattr(self.captcha_solver, "service", "solver"),
                self._solver_state.get("task_type", "unknown"),
            )
            return True
        else:
            logger.error(
                "Automatic CAPTCHA solving failed (solver=%s, last_status=%s, "
                "error=%s)",
                getattr(self.captcha_solver, "service", "solver"),
                self._solver_state.get("status", "unknown"),
                self._solver_state.get("error") or "none",
            )
            return False

    def _prepare_captcha(self, metadata: Dict) -> Dict:
        """Obtain a CAPTCHA token for this request and return ``metadata`` unchanged.

        If no manual token is set, attempts automatic solving as fallback. The
        token is **not** stored in ``metadata``: SheerID's
        ``collectStudentPersonalInfo`` schema defines ``captchaToken`` as a
        top-level sibling of ``metadata``, so callers must merge the result of
        :meth:`_captcha_body_fields` into the request body.
        """
        self._require_open_attempt()
        if not self.captcha_token:
            self._auto_solve_captcha(self.resolve_captcha_page_url(metadata))
        return metadata

    def _captcha_body_fields(self) -> Dict:
        """Return the top-level request fields that carry the CAPTCHA token.

        SheerID expects ``{"captchaToken": "<token>", ...}`` next to
        ``metadata`` in the step body. Nesting it inside ``metadata`` makes the
        server ignore it and answer ``invalidCaptchaToken``.
        """
        self._require_open_attempt()
        if self.captcha_token:
            return {"captchaToken": self.captcha_token}
        if self._solve_attempted:
            raise ValueError(
                f"CAPTCHA provider returned no token ({self._solver_state.get('status', 'unknown')}); "
                "information was not submitted. No replacement task requested. Provider charges may apply."
            )
        logger.warning(
            "No CAPTCHA token available for this request; SheerID is "
            "expected to reject it (solver configured=%s)",
            bool(self.captcha_solver and self.captcha_solver.is_enabled()),
        )
        return {}

    # ------------------------------------------------------------------
    # Document upload (docUpload -> PUT uploadUrl -> POST submissionUrl)
    # ------------------------------------------------------------------

    def _step_url(self, step: str) -> str:
        """Return the canonical URL of one SheerID verification step."""
        return (
            f"{self.base_url}/rest/v2/verification/"
            f"{self.verification_id}/step/{step}"
        )

    def _resolve_returned_url(self, value: object, fallback_step: str) -> str:
        """Use a URL SheerID returned, exactly as documented.

        SheerID's API contract says returned URLs (``submissionUrl``,
        ``uploadUrl``) must be used unchanged. A relative path is joined to the
        API host; an absolute URL is only accepted when it belongs to SheerID,
        so a malformed response can never redirect credentials elsewhere.
        """
        if isinstance(value, str):
            candidate = value.strip()
            if candidate.startswith("/"):
                return f"{self.base_url}{candidate}"
            if candidate.startswith("https://"):
                host = candidate[len("https://"):].split("/", 1)[0].split(":", 1)[0].lower()
                if host == "sheerid.com" or host.endswith(".sheerid.com"):
                    return candidate
                logger.warning(
                    "Ignoring a returned URL outside SheerID (%s); using %s",
                    host,
                    fallback_step,
                )
        return self._step_url(fallback_step)

    @staticmethod
    def _body_excerpt(data: object, limit: int = 300) -> str:
        """Return a short, secret-free excerpt of a SheerID response body."""
        if isinstance(data, (dict, list)):
            text = json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)
        else:
            text = str(data or "")
        return text[:limit]

    def _step_error(
        self,
        step_name: str,
        data: object,
        status: Optional[int],
        reason: str = "SheerID rejected the request",
    ) -> SheerIDStepError:
        """Build a descriptive error from a SheerID step response."""
        error_ids = self._error_ids(data)
        current_step = data.get("currentStep") if isinstance(data, dict) else None
        system_message = (
            data.get("systemErrorMessage") if isinstance(data, dict) else None
        )
        details = [
            f"HTTP {status}" if status is not None else "no HTTP status",
            f"currentStep={current_step or 'unknown'}",
            f"errorIds={', '.join(error_ids) or 'none'}",
        ]
        if system_message:
            details.append(f"systemErrorMessage={system_message}")
        return SheerIDStepError(
            f"{step_name}: {reason} ({'; '.join(details)})",
            step=step_name,
            http_status=status,
            error_ids=error_ids,
            current_step=current_step,
            system_error_message=system_message,
            body_excerpt=self._body_excerpt(data),
        )

    def _require_step_success(
        self, step_name: str, data: object, status: Optional[int]
    ) -> None:
        """Raise a descriptive error unless a step response reports success."""
        if not isinstance(data, dict):
            raise self._step_error(
                step_name, data, status, reason="SheerID returned a non-JSON response"
            )
        if status is None or not (200 <= status < 300):
            raise self._step_error(step_name, data, status)
        if self._error_ids(data) or data.get("currentStep") == "error":
            raise self._step_error(step_name, data, status)

    @staticmethod
    def detect_mime_type(content: bytes) -> Optional[str]:
        """Return the MIME type of the file bytes, or None when unrecognised."""
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if content.startswith(b"%PDF"):
            return "application/pdf"
        return None

    def _document_descriptor(
        self, file_name: str, mime_type: str, content: bytes
    ) -> Dict:
        """Validate one file against SheerID's FileUploadDescriptor schema.

        ``fileName``, ``mimeType`` and ``fileSize`` are required, ``fileSize``
        must be between 1 byte and 10 MB, and the declared MIME type has to
        match the actual bytes: a mismatch is rejected by SheerID as a bad
        request before any upload happens.
        """
        if not isinstance(file_name, str) or not file_name.strip():
            raise ValueError("Document upload needs a non-empty file name")
        if "/" in file_name or "\\" in file_name:
            raise ValueError(
                f"Document file name must not contain a path: {file_name!r}"
            )
        if mime_type not in self.SUPPORTED_UPLOAD_MIME_TYPES:
            raise ValueError(
                f"Unsupported document MIME type {mime_type!r}; SheerID accepts "
                f"{', '.join(self.SUPPORTED_UPLOAD_MIME_TYPES)}"
            )
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("Document content must be bytes")
        size = len(content)
        if not 1 <= size <= self.MAX_UPLOAD_BYTES:
            raise ValueError(
                f"Document size {size} bytes is outside SheerID's accepted range "
                f"(1 - {self.MAX_UPLOAD_BYTES} bytes)"
            )
        detected = self.detect_mime_type(content)
        if detected and detected != mime_type:
            raise ValueError(
                f"Document {file_name!r} is {detected} but was declared as "
                f"{mime_type}; SheerID rejects the mismatch"
            )
        return {"fileName": file_name, "mimeType": mime_type, "fileSize": size}

    def _initiate_document_upload(
        self, files: Sequence[Dict], step_name: str = "Document upload"
    ) -> Tuple[List[Dict], str]:
        """Ask SheerID for one upload slot per file and validate the answer.

        Request body is ``{"files": [FileUploadDescriptor, ...]}``; the 200
        response carries a ``documents`` list with one entry per file (same
        order) and a ``submissionUrl``. Every one of those is checked here so
        an incomplete response fails with its actual reason instead of a
        generic "Failed to obtain upload URL".
        """
        body = {"files": list(files)}
        report("Requesting document upload slots from SheerID.")
        data, status = self._request("POST", self._step_url("docUpload"), body)
        self._require_step_success(step_name, data, status)

        documents = data.get("documents")
        if not isinstance(documents, list) or not documents:
            raise self._step_error(
                step_name,
                data,
                status,
                reason="response contains no documents list, so there is no upload URL",
            )
        if len(documents) != len(files):
            raise self._step_error(
                step_name,
                data,
                status,
                reason=(
                    f"response lists {len(documents)} document(s) for "
                    f"{len(files)} submitted file(s)"
                ),
            )

        for index, document in enumerate(documents):
            if not isinstance(document, dict):
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=f"document {index + 1} is not an object",
                )
            document_errors = document.get("errors") or []
            if document_errors:
                raise SheerIDStepError(
                    f"{step_name}: SheerID reported an error for document "
                    f"{index + 1} ({self._body_excerpt(document_errors)})",
                    step=step_name,
                    http_status=status,
                    error_ids=self._error_ids(data),
                    current_step=data.get("currentStep"),
                    body_excerpt=self._body_excerpt(document),
                )
            upload_url = document.get("uploadUrl")
            if not isinstance(upload_url, str) or not upload_url.startswith("https://"):
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"document {index + 1} has no usable uploadUrl "
                        f"(status={document.get('status')})"
                    ),
                )
            returned_mime = document.get("mimeType")
            if returned_mime and returned_mime != files[index]["mimeType"]:
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"SheerID registered {returned_mime} for document "
                        f"{index + 1} but {files[index]['mimeType']} was described"
                    ),
                )
            returned_size = document.get("fileSize")
            if isinstance(returned_size, int) and returned_size != files[index]["fileSize"]:
                raise self._step_error(
                    step_name,
                    data,
                    status,
                    reason=(
                        f"SheerID registered {returned_size} bytes for document "
                        f"{index + 1} but {files[index]['fileSize']} bytes were described"
                    ),
                )

        submission_url = self._resolve_returned_url(
            data.get("submissionUrl"), "completeDocUpload"
        )
        logger.info(
            "SheerID returned %d upload slot(s); submission URL resolved",
            len(documents),
        )
        return documents, submission_url

    def _upload_documents(
        self,
        documents: Sequence[Dict],
        contents: Sequence[bytes],
        step_name: str = "Document upload",
    ) -> None:
        """PUT every local file to its own pre-signed upload URL."""
        total = len(contents)
        for index, (document, content) in enumerate(zip(documents, contents), start=1):
            report(f"Uploading document {index}/{total} to SheerID storage.")
            mime_type = document.get("mimeType") or "application/octet-stream"
            if not self._upload_to_s3(document["uploadUrl"], content, mime_type):
                status = getattr(self, "_last_upload_status", None)
                raise SheerIDStepError(
                    f"{step_name}: upload of document {index}/{total} failed "
                    f"(HTTP {status if status is not None else 'unknown'})",
                    step=step_name,
                    http_status=status,
                )
            logger.info("Document %d/%d uploaded", index, total)
        report("Documents uploaded; waiting for SheerID to accept the submission.")

    def _complete_document_upload(
        self, submission_url: Optional[str] = None, step_name: str = "Document submission"
    ) -> Dict:
        """Tell SheerID the uploads are finished, using its own submission URL."""
        url = submission_url or self._step_url("completeDocUpload")
        report("Finalizing the document submission with SheerID.")
        data, status = self._request("POST", url)
        self._require_step_success(step_name, data, status)
        if data.get("currentStep") not in ("pending", "success"):
            raise self._step_error(
                step_name,
                data,
                status,
                reason="SheerID did not confirm the submission (unexpected currentStep)",
            )
        return data

    @staticmethod
    def _step_succeeded(data: object, status: Optional[int]) -> bool:
        """Return True when a step response is a real success."""
        return (
            isinstance(data, dict)
            and status is not None
            and 200 <= status < 300
            and not BaseSheerIDVerifier._error_ids(data)
            and data.get("currentStep") != "error"
        )

    @staticmethod
    def address_in_state(state: object) -> str:
        """Return the first email address inside a verification state, or ''.

        The state is not documented, so every value is searched for a key that
        names an address. The address tells the user where SheerID sent the
        code of a link that was already waiting at the email step.
        """
        stack = [state]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                for key, value in item.items():
                    if isinstance(value, str):
                        name = str(key).lower()
                        if "email" in name and "@" in value:
                            return value
                    else:
                        stack.append(value)
            elif isinstance(item, list):
                stack.extend(item)
        return ""


    def _drop_inbox(self) -> None:
        """Close and forget a temporary inbox that SheerID will not use.

        Called when an emailAddressOverride is refused: the confirmation stays
        on the school address, so waiting on this inbox can never succeed.
        """
        inbox = getattr(self, "inbox", None)
        self.inbox = None
        if inbox is None:
            return
        closer = getattr(inbox, "close", None)
        if callable(closer):
            try:
                closer()
                return
            except Exception:
                pass
        client = getattr(inbox, "_client", None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def prepare_email_inbox(
        self, first_name: str = "", last_name: str = ""
    ) -> Optional[str]:
        """Open a real inbox and return its address, or None when unavailable.

        The address is used as the verified email, so SheerID sends the loop
        message to a mailbox the bot can read. When creation fails, ``None`` is
        returned and the caller keeps its old generated address.
        """
        self.inbox = temp_email.create_inbox(first_name, last_name)
        if not self.inbox:
            return None
        report("Opened a temporary mailbox for the SheerID email step.")
        return self.inbox.address

    def _override_email_loop_address(self, address: str) -> Optional[Dict]:
        """Ask SheerID to send an open loop's email to another address.

        ``POST /step/emailLoop/emailAddressOverride`` is the documented way to
        replace the address of a loop that is already open, and it needs no API
        token. SheerID checks the address domain before it sends the message.
        The response is returned when it is accepted (the loop may even be
        complete), and ``None`` when it is refused, so the caller keeps the
        earlier address and its code.
        """
        report(f"Asking SheerID to send its email to {address}.")
        try:
            data, status = self._request(
                "POST",
                self._step_url("emailLoop") + "/emailAddressOverride",
                {"emailAddress": address},
            )
        except Exception as exc:
            logger.warning("The email address override failed: %s", exc)
            return None
        if 200 <= (status or 0) < 300 and isinstance(data, dict) and not self._error_ids(data):
            return data
        ids = self._error_ids(data)
        if "invalidRequest" in ids:
            # The program itself refuses the override, for every address. The
            # loop keeps the address of its earlier try, so its code can never
            # be read from a new one.
            logger.warning(
                "SheerID does not allow a new email address on this link's "
                "email step (HTTP %s); the code stays with the address from "
                "the earlier try",
                status,
            )
            return None
        logger.warning(
            "SheerID refused the new email-loop address %s (HTTP %s, errorIds=%s)",
            address,
            status,
            ", ".join(ids) or "none",
        )
        return None

    def resend_email_loop_token(self) -> int:
        """Ask SheerID to send a new email-loop code; return the HTTP status.

        ``GET /step/emailLoop/retry`` is SheerID's own resend, and it needs no
        API token. It is used when the code does not arrive, because the first
        message can be lost or filtered. ``429`` means the link has sent its
        maximum number of codes (``maxEmailLoopAttemptsExceeded``), so that
        link can never be finished and a new link is needed.
        """
        try:
            data, status = self._request(
                "GET", self._step_url("emailLoop") + "/retry"
            )
        except Exception as exc:
            logger.warning("SheerID email resend failed: %s", exc)
            return 0
        status = int(status or 0)
        if 200 <= status < 300:
            logger.info("SheerID sent a new email-loop code")
            return status
        logger.warning(
            "SheerID did not send a new email-loop code (HTTP %s, errorIds=%s)",
            status,
            ", ".join(self._error_ids(data)) or "none",
        )
        return status

    def _complete_email_loop(self) -> Dict:
        """Read SheerID's email and submit its token, like a human click.

        The token from the message is posted to the documented
        ``POST /step/emailLoop`` endpoint. When no message arrives, the old
        cancel request is tried, so a program that allows the cancel still
        finishes.
        """
        if self.email_token_provider is not None:
            return self._complete_email_loop_with_user_code()
        if self.inbox is not None:
            report("Waiting for the SheerID email in the temporary inbox.")
            token = self.inbox.wait_for_token(
                on_wait=lambda elapsed, total: report(
                    f"Still waiting for the SheerID email code — {elapsed}s of {total}s. "
                    "The message can take a few minutes."
                )
            )
            if token:
                report("SheerID email received; submitting its code.")
                link = getattr(self.inbox, "last_link", "") or ""
                return self._submit_email_token(token, link=link)
            logger.warning(
                "No SheerID email arrived; falling back to the email-loop cancel"
            )
        return self._skip_email_loop()

    def _complete_email_loop_with_user_code(self) -> Dict:
        """Submit the code the user sends, and ask once more if it is refused.

        A mistyped or half-copied code leaves the step open, so a second answer
        saves the whole run. When SheerID closes the verification instead, the
        error is raised at once.
        """
        for attempt in (1, 2):
            report(
                "Asking the user for the code SheerID sent to their inbox."
                if attempt == 1
                else "SheerID refused that code; asking the user for another one."
            )
            token = self.email_token_provider()
            if not token:
                raise self._step_error(
                    "Email loop code",
                    {"currentStep": "emailLoop"},
                    None,
                    reason=(
                        "the SheerID email code was not received from the user in time; "
                        "the verification is still open and can be finished with a new code"
                    ),
                )
            try:
                report("SheerID email code received from the user; submitting it.")
                return self._submit_email_token(token)
            except SheerIDStepError as exc:
                if attempt == 2 or exc.current_step != "emailLoop":
                    raise
                logger.warning(
                    "SheerID refused the user's code and the step is still open; "
                    "the user is asked again"
                )
        raise AssertionError("the loop above always returns or raises")

    def _open_email_link(self, link: str) -> Optional[Dict]:
        """Open the link from SheerID's email in the open browser.

        This is the exact action a person takes. SheerID's fraud rules accept
        the click far more often than a JSON post of the bare token, so the
        link is tried first. The verification state is returned when SheerID
        left the email step; ``None`` means the caller should post the token.
        """
        report("Opening the link inside SheerID's email in the browser.")
        # A short, uneven pause matches a person reading the email before clicking.
        # Instant navigation after the message arrives is a common fraud signal,
        # even on a residential proxy.
        human_pause(2.5, 6.0)
        try:
            if hasattr(self._browser, "_refresh_cookies"):
                self._browser._refresh_cookies()
            self._browser.goto(link)
            # Let the page settle before we read the verification state.
            human_pause(1.0, 2.5)
        except Exception as exc:
            logger.warning("Could not open the email link in the browser: %s", exc)
            return None
        try:
            state, status = self._verification_state()
        except Exception as exc:  # a failed read must not skip the token post
            logger.warning("Could not read the state after the email link: %s", exc)
            return None
        current = state.get("currentStep") if isinstance(state, dict) else None
        if self._step_succeeded(state, status) and current != "emailLoop":
            logger.info(
                "Email loop completed by its link; verification is at %s", current
            )
            return state
        logger.warning(
            "The email link did not finish the loop (HTTP %s, currentStep=%s, "
            "errorIds=%s)",
            status,
            current,
            ", ".join(self._error_ids(state)) or "none",
        )
        return None

    def _submit_email_token(self, token: str, link: str = "") -> Dict:
        """Send one emailed token to SheerID, like a click on the email link.

        When the email carries a link and the browser is open, the link is
        opened first. A refused link falls back to posting the token.
        """
        if not link and self.program_id and self.verification_id and token:
            link = (
                f"{self.base_url}/verify/{self.program_id}/"
                f"?verificationId={self.verification_id}&emailToken={token}"
            )
            logger.info("Built the email link from the token: %s", link)
        if link and self._browser is not None:
            state = self._open_email_link(link)
            if state is not None:
                return state
        data, status = self._request(
            "POST", self._step_url("emailLoop"), {"emailToken": token}
        )
        current = data.get("currentStep") if isinstance(data, dict) else None
        if self._step_succeeded(data, status) and current != "emailLoop":
            logger.info("Email loop completed; verification is at %s", current)
            return data
        logger.warning(
            "SheerID refused the emailed token (HTTP %s, currentStep=%s, errorIds=%s)",
            status,
            current,
            ", ".join(self._error_ids(data)) or "none",
        )
        if current == "emailLoop" and status is not None and 400 <= status < 500:
            # The step is still open, so the token may be expected under the
            # other field name. A refused post never moves the step forward.
            data, status = self._request(
                "POST", self._step_url("emailLoop"), {"token": token}
            )
            current = data.get("currentStep") if isinstance(data, dict) else None
            if self._step_succeeded(data, status) and current != "emailLoop":
                logger.info("Email loop completed with the second field name")
                return data
        raise self._step_error(
            "Email loop code",
            data,
            status,
            reason="SheerID rejected the code from its own email",
        )

    def _skip_email_loop(self) -> Dict:
        """Cancel SheerID's email loop so the upload step can start.

        ``DELETE /step/emailLoop`` is the only documented call that needs no
        SheerID API token: it cancels the running loop and moves the
        verification to ``docUpload``. ``/emailLoop/resume`` and
        ``/emailLoop/retrieveToken`` are protected by an API token the bot does
        not have (they answer ``invalidApiToken``), so they are not used.

        The cancel is accepted only while the verification is at the loop. A
        refused cancel (``invalidStep``) is followed by a state read: when
        SheerID already left the loop, that new step is used instead of failing
        the whole attempt.
        """
        report("SheerID is waiting for an email code; cancelling that step.")
        data: object = {}
        status: Optional[int] = None
        for attempt, wait in ((1, 0.5), (2, 1.0), (3, 1.5)):
            data, status = self._request("DELETE", self._step_url("emailLoop"))
            current = data.get("currentStep") if isinstance(data, dict) else None
            if self._step_succeeded(data, status) and current != "emailLoop":
                logger.info("Email loop cancelled; verification is at %s", current)
                return data
            logger.warning(
                "Email loop cancel attempt %d was refused "
                "(HTTP %s, currentStep=%s, errorIds=%s)",
                attempt,
                status,
                current,
                ", ".join(self._error_ids(data)) or "none",
            )
            latest, latest_status = self._verification_state()
            latest_step = latest.get("currentStep") if isinstance(latest, dict) else None
            if latest_step == "error":
                # SheerID has closed the verification: more cancel attempts only
                # add minutes to the wait and can never succeed.
                raise self._step_error(
                    "Email loop skip",
                    latest,
                    latest_status,
                    reason=(
                        "SheerID closed the verification while it waited for the "
                        "email code"
                    ),
                )
            if self._step_succeeded(latest, latest_status) and latest_step not in (
                None,
                "emailLoop",
                "error",
            ):
                logger.info(
                    "SheerID already left the email loop; verification is at %s",
                    latest_step,
                )
                return latest
            time.sleep(wait)
        raise self._step_error(
            "Email loop skip",
            data,
            status,
            reason=(
                "SheerID refused to cancel the email step; this verification "
                "needs the email code"
            ),
        )

    # ------------------------------------------------------------------
    # Verification session: real step, age and replacement
    # ------------------------------------------------------------------

    def _verification_state(self) -> Tuple[Optional[Dict], Optional[int]]:
        """Ask SheerID for the verification's current state before acting on it.

        A step is only ever sent after this read, so the flow follows the step
        SheerID actually reports instead of assuming the one in the link.
        """
        report("Checking the verification's current step with SheerID.")
        data, status = self._request(
            "GET",
            f"{self.my_sheerid_url}/rest/v2/verification/{self.verification_id}",
        )
        if status == 200 and isinstance(data, dict):
            step = data.get("currentStep")
            expected = getattr(self, "_expected_step", None)
            # An empty string is not a real expected step. check_step() returns
            # "" when the pre-check could not read the state (proxy hiccup,
            # empty response). Treating "" as expected makes a healthy
            # collectStudentPersonalInfo look like a state change.
            if (
                expected
                and not getattr(self, "_state_check_consumed", False)
            ):
                if step != expected:
                    logger.error(
                        "state changed between checks: expected=%s got=%s",
                        expected,
                        step,
                    )
                    self._state_check_consumed = True
                    raise SheerIDStepError(
                        "state changed between checks",
                        step="Verification state",
                        current_step=step,
                        http_status=status,
                    )
                self._state_check_consumed = True
            logger.info(
                "SheerID reports currentStep=%s (verification %s)",
                step,
                self.verification_id,
            )
            return data, status
        logger.warning(
            "Status read for verification %s returned HTTP %s: %s",
            self.verification_id,
            status,
            self._body_excerpt(data, 200),
        )
        return None, status

    def check_problem(self, allow_email_loop: bool = False) -> Optional[str]:
        """Explain why this verifier's link cannot be used (instance version).

        Works on the current HTTP client and profile; no new object is created.
        """
        self._checked_step = None
        self._checked_step_ts = 0.0
        state, status = None, None
        try:
            state, status = self._verification_state()
            if isinstance(state, dict):
                step = state.get("currentStep")
                self._checked_step = step if isinstance(step, str) else None
                self._checked_step_ts = time.monotonic()
        except Exception:
            pass
        return self._link_problem_from_state(
            allow_email_loop=allow_email_loop,
            state=state,
            status=status,
            has_state=True,
        )

    def check_step(self) -> str:
        """Return the step SheerID reports for this verifier (instance version)."""
        # Переиспользуем шаг, только что полученный в check_problem(), без лишнего GET.
        cached_step = getattr(self, "_checked_step", None)
        cached_ts = getattr(self, "_checked_step_ts", 0.0) or 0.0
        if cached_step and cached_ts and (time.monotonic() - cached_ts) < 5.0:
            return cached_step
        try:
            state, _ = self._verification_state()
            step = state.get("currentStep") if isinstance(state, dict) else None
            self._checked_step = step if isinstance(step, str) else None
            self._checked_step_ts = time.monotonic()
            return step if isinstance(step, str) else ""
        except Exception as exc:
            logger.info("Link step check skipped (%s)", exc)
            return ""

    def _link_problem_from_state(
        self,
        allow_email_loop: bool = False,
        state: Optional[Dict] = None,
        status: Optional[int] = None,
        has_state: bool = False,
    ) -> Optional[str]:
        """Return a user message when the link is already done or dead."""
        if not has_state:
            state, status = self._verification_state()
        if state is None:
            if status == 404:
                return (
                    "❌ SheerID does not know this link (expired or deleted).\n"
                    "Open the offer page again for a new link.\n"
                    "No credit was taken."
                )
            return None
        step = state.get("currentStep")
        if step == "error":
            detail = (
                state.get("systemErrorMessage")
                or ", ".join(self._error_ids(state))
                or "no reason given"
            )
            return (
                "❌ This SheerID link is already closed.\n"
                f"Reason: {detail}\n"
                "Open the offer page again for a new link.\n"
                "No credit was taken."
            )
        if step == "emailLoop" and not allow_email_loop:
            return (
                "⚠️ SheerID is already waiting for an email code on this link. "
                "The bot cannot read that mailbox, so it cannot finish this link.\n"
                "Open the offer page again for a new link.\n"
                "No credit was taken."
            )
        if step in ("pending", "success"):
            return (
                f"ℹ️ This link is already at '{step}'. Nothing is left to submit.\n"
                "No credit was taken."
            )
        return None

    def _unusable_session_reason(
        self, state: Optional[Dict], status: Optional[int]
    ) -> Optional[Tuple[str, str]]:
        """Explain why an existing verification cannot be continued.

        ``None`` means the verification is usable. Only a verification SheerID
        no longer knows (404) or one it closed with ``currentStep: error`` is
        unusable. The age of the verification is not a reason to stop: an old
        link that SheerID still accepts is submitted normally, because the bot
        cannot create a replacement (see ``_start_fresh_verification``).
        """
        if state is None:
            if status == 404:
                return (
                    "missing",
                    "SheerID no longer recognises this verification (expired or unknown link)",
                )
            return None
        step = state.get("currentStep")
        if step == "error":
            detail = (
                state.get("systemErrorMessage")
                or ", ".join(self._error_ids(state))
                or "no reason given"
            )
            return (
                "error",
                f"SheerID closed this verification after an earlier failure ({detail})",
            )
        return None

    def _start_fresh_verification(
        self,
        collect_step: str,
        body: Dict,
        reason: str,
        http_status: Optional[int] = None,
        error_ids: Optional[Sequence[str]] = None,
    ) -> Tuple[Dict, int]:
        """Stop with a clear reason when the link cannot be continued.

        A new verification can only be started with a SheerID API token. Both
        ``POST /rest/v2/verification`` and
        ``POST /rest/v2/verification/program/{programId}/step/{step}`` answer
        ``401 invalidApiToken`` for a browser link, so the bot cannot create
        one. Asking anyway only adds a confusing 401 to the log and hides the
        real cause, so the attempt stops here and the user is asked for a new
        link from the offer page.
        """
        logger.warning(
            "Verification %s cannot be continued (%s); a new link is needed",
            self.verification_id,
            reason,
        )
        raise SheerIDStepError(
            f"The SheerID link cannot be continued: {reason}. "
            "Open the offer page again to get a new verification link, then run "
            "the command with it.",
            step="Start verification",
            http_status=http_status,
            error_ids=error_ids,
            current_step="error",
        )

    def submit_collect_step(self, collect_step: str, body: Dict) -> Tuple[Dict, int]:
        browser = getattr(self, "_browser", None)
        if browser is not None and hasattr(browser, "look_around"):
            browser.look_around()
        """Submit the personal-info step only to a verification that wants it.

        The current step is read from SheerID first. A verification that is
        already past the info step is returned as-is, a dead or expired one is
        replaced by a fresh verification, and a step SheerID is not expecting is
        refused with its real reason instead of being posted blindly.
        """
        state, status = self._verification_state()
        current = state.get("currentStep") if isinstance(state, dict) else None
        if current == "emailLoop":
            # A link that is already at the loop never reaches an upload step on
            # its own. When a code source is set, the loop is finished with the
            # code; otherwise it is cancelled here as well.
            if self.email_token_provider is not None:
                logger.info("SheerID is already at 'emailLoop'; asking for its code")
                requested = ""
                if isinstance(body, dict):
                    value = body.get("email")
                    requested = value.strip() if isinstance(value, str) else ""
                # The loop keeps the address of the earlier try, so SheerID does
                # not mail the address submitted now. The override moves the
                # loop to it, and only a refused override keeps the old address.
                moved = (
                    self._override_email_loop_address(requested)
                    if requested
                    else None
                )
                if moved is not None:
                    self.email_loop_address = requested
                    logger.info(
                        "SheerID moved the email loop to %s (currentStep=%s)",
                        requested,
                        moved.get("currentStep"),
                    )
                    if moved.get("currentStep") != "emailLoop":
                        return moved, status
                else:
                    self.email_loop_preexisting = True
                    self.email_loop_address = self.address_in_state(state)
                    logger.info(
                        "The link waited at the email step before this run and "
                        "SheerID kept its address; its code went to %s",
                        self.email_loop_address or "an earlier address",
                    )
                return self._complete_email_loop(), status
            # No code source yet: move the open loop to a fresh inbox the bot
            # can read, then submit its token. A refused override keeps the
            # earlier address, so its cancel is the only option left.
            first = last = ""
            if isinstance(body, dict):
                first = str(body.get("firstName") or "")
                last = str(body.get("lastName") or "")
            inbox_address = self.inbox.address if self.inbox else self.prepare_email_inbox(first, last)
            if inbox_address:
                moved = self._override_email_loop_address(inbox_address)
                if moved is not None and moved.get("currentStep") != "emailLoop":
                    return moved, status
                if moved is not None:
                    self.email_loop_address = inbox_address
                    return self._complete_email_loop(), status
                logger.warning(
                    "SheerID kept the earlier email address, so the bot cannot "
                    "read the code; cancelling the loop"
                )
            logger.info("SheerID is already at 'emailLoop'; cancelling it")
            return self._skip_email_loop(), status
        if current in ("docUpload", "pending", "success", "sso"):
            logger.info(
                "Skipping '%s': SheerID is already at '%s'", collect_step, current
            )
            return state, status
        problem = self._unusable_session_reason(state, status)
        if problem:
            return self._start_fresh_verification(
                collect_step,
                body,
                problem[1],
                http_status=status,
                error_ids=self._error_ids(state) if isinstance(state, dict) else None,
            )
        if current and current != collect_step:
            raise SheerIDStepError(
                f"Not submitting '{collect_step}': SheerID expects '{current}' first",
                step="Collect personal info",
                http_status=status,
                error_ids=self._error_ids(state),
                current_step=current,
            )
        if current == collect_step and self._error_ids(state):
            raise self._step_error(
                "Collect personal info",
                state,
                status,
                reason="SheerID still reports an error on this step",
            )
        payload, status = self._request("POST", self._step_url(collect_step), body)
        self._require_step_success(f"Step '{collect_step}'", payload, status)
        self._email_submitted_now = True
        if payload.get("currentStep") == "emailLoop":
            # Если код вводит пользователь (email_token_provider), сразу запрашиваем его
            # без попыток отменить шаг или подменить адрес на временный ящик.
            if self.inbox is None and self.email_token_provider is None:
                try:
                    cancelled = self._skip_email_loop()
                    if isinstance(cancelled, dict) and cancelled.get("currentStep") not in (
                        None,
                        "emailLoop",
                        "error",
                    ):
                        return cancelled, status
                except SheerIDStepError:
                    # SheerID closed the verification or refused; fall through
                    # to the temporary-inbox path when it is still usable.
                    pass
                if temp_email.is_enabled():
                    first = ""
                    last = ""
                    if isinstance(body, dict):
                        first = (body.get("firstName") or "").strip()
                        last = (body.get("lastName") or "").strip()
                    inbox_address = self.prepare_email_inbox(first, last)
                    if inbox_address:
                        moved = self._override_email_loop_address(inbox_address)
                        if moved is not None:
                            self.email_loop_address = inbox_address
                            if moved.get("currentStep") != "emailLoop":
                                return moved, status
                            # Override accepted and still at emailLoop: the
                            # confirmation will arrive in the temporary inbox.
                            payload = self._complete_email_loop()
                            return payload, status
                        # Override refused (invalidRequest). SheerID keeps the
                        # school address, so the temporary inbox will never
                        # receive the message. Drop it; waiting 7 minutes here
                        # is wasted.
                        logger.warning(
                            "SheerID refused to move the email loop to %s "
                            "(invalidRequest); dropping the unused temporary inbox",
                            inbox_address,
                        )
                        self._drop_inbox()
                        raise SheerIDStepError(
                            "SheerID requires an email code for this link, refused "
                            "to cancel the step, and refused to send the code to a "
                            "mailbox the bot can read. The code went to the school "
                            "address and cannot be retrieved.",
                            step="Email loop",
                            http_status=400,
                            error_ids=["invalidRequest", "invalidStep"],
                            current_step="emailLoop",
                        )
            # Inbox was prepared before submit (mode=inbox): the message went
            # there, so it is safe to wait for it.
            payload = self._complete_email_loop()
        return payload, status

    def _advance_to_document_upload(
        self, current_step: Optional[str] = None, error_ids: Optional[Sequence[str]] = None
    ) -> str:
        """Return the step to use for the upload, based on SheerID's real state.

        The step is read again from SheerID rather than trusted from an earlier
        response, then the loops that come before ``docUpload`` are skipped
        through their documented endpoints.
        """
        state, status = self._verification_state()
        if state is None:
            raise SheerIDStepError(
                "Document upload was not attempted: the verification state could not be read "
                f"(HTTP {status})",
                step="Document upload",
                http_status=status,
                error_ids=error_ids,
            )
        if state.get("currentStep") == "error" or self._error_ids(state):
            raise self._step_error(
                "Document upload",
                state,
                status,
                reason="SheerID reports an error before the upload",
            )
        current_step = state.get("currentStep")
        for _ in range(3):
            if current_step == "emailLoop":
                # Finish the loop through the inbox when this run submitted the
                # address; a link that arrived already at the loop has no such
                # inbox, so its cancel is the only option left.
                finish_with_code = (
                    self._email_submitted_now or self.email_token_provider is not None
                )
                data = (
                    self._complete_email_loop()
                    if finish_with_code
                    else self._skip_email_loop()
                )
                current_step = data.get("currentStep") or current_step
                logger.info("Email loop skipped; verification is at %s", current_step)
                continue
            if current_step == "sso":
                report("Asking SheerID to skip the SSO step.")
                data, sso_status = self._request("DELETE", self._step_url("sso"))
                self._require_step_success("SSO skip", data, sso_status)
                current_step = data.get("currentStep") or current_step
                logger.info("SSO skipped; verification is at %s", current_step)
                continue
            break
        if current_step in ("docUpload", "pending", "success"):
            return current_step
        raise SheerIDStepError(
            f"Document upload was not attempted: SheerID is at "
            f"'{current_step}', not 'docUpload' "
            f"(errorIds: {', '.join(error_ids or []) or 'none'})",
            step="Document upload",
            http_status=status,
            error_ids=error_ids,
            current_step=current_step,
        )

    def describe_captcha_state(self) -> Dict:
        """Return a secret-free snapshot of the CAPTCHA state for logging."""
        solver_state = self._solver_state
        return {
            "token_present": bool(self.captcha_token),
            "token_source": (
                "manual"
                if self._manual_captcha_token
                else "solver"
                if self.captcha_token
                else "none"
            ),
            "solver_configured": bool(
                self.captcha_solver and self.captcha_solver.is_enabled()
            ),
            "solver_service": getattr(self.captcha_solver, "service", ""),
            "solver_page_url": getattr(self.captcha_solver, "page_url", ""),
            "solver_page_action": getattr(self.captcha_solver, "page_action", ""),
            "solver_last_status": solver_state.get("status", "idle"),
            "solver_last_task_type": solver_state.get("task_type", ""),
            "solver_last_provider_status": solver_state.get("provider_status", ""),
            "solver_last_error": solver_state.get("error", ""),
            "captcha_rejected": self._captcha_rejected,
            "captcha_accepted_by_sheerid": self._captcha_accepted_by_sheerid,
            "retry_used": False,
            "provider_reported_cost": solver_state.get("cost"),
            "capsolver_create_requests": solver_state.get("create_requests", 0),
        }

    def close(self) -> None:
        """Close the verifier and release resources."""
        if not self._closed:
            try:
                if getattr(self, "_http_client", None) is not None:
                    self._http_client.close()
            except Exception:
                pass
            try:
                self._drop_inbox()
            except Exception:
                pass
            try:
                if getattr(self, "_browser", None) is not None:
                    self._browser.close()
                    self._browser = None
            except Exception:
                pass
            self._closed = True

    def __enter__(self):
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - ensures resources are cleaned up."""
        self.close()

    def __del__(self):
        """Destructor - best effort cleanup."""
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def _mask_proxy(proxy: str) -> str:
        """Hide credentials in a proxy URL before it is logged."""
        if not proxy:
            return ""
        if "@" in proxy:
            prefix, _, host = proxy.rpartition("@")
            return "***@" + host
        return proxy

    def _rotate_proxy(self) -> bool:
        """Switch the verifier to another free proxy and rebuild its client.

        Only the free pool rotates. A fixed ``SHEERID_PROXY`` is kept, because
        the operator chose it. Returns True when a new proxy was installed.
        """
        if not self._proxy_pool_enabled:
            return False
        new_proxy = proxy_pool.next_proxy()
        if not new_proxy or new_proxy == self.proxy:
            return False
        self.proxy = new_proxy
        try:
            self._http_client.close()
        except Exception:
            pass
        self._http_client = httpx.Client(proxy=new_proxy, timeout=self._client_timeout)
        logger.info(
            "SheerID switched to another free proxy (%s)",
            self._mask_proxy(new_proxy),
        )
        return True

    def _network_retry(self) -> None:
        """Retry after a network error: change the proxy only, keep identity.

        The browser profile (nonce, User-Agent, verificationId) is deliberately
        left untouched. Only the proxy and the HTTP client are rebuilt, so a
        transient network failure never resets the identity SheerID already saw.
        """
        changed = False
        if self._proxy_pool_enabled and not self._fixed_proxy:
            new_proxy = proxy_pool.next_proxy()
            if new_proxy and new_proxy != self.proxy:
                self.proxy = new_proxy
                changed = True
        # Rebuild the client only when the proxy actually changed, so a fixed
        # proxy (or a pool that returned the same one) keeps its client and a
        # transient failure does not discard a working connection.
        if changed:
            if getattr(self, "_http_client", None) is not None:
                try:
                    self._http_client.close()
                except Exception:
                    pass
            client_kwargs = {"timeout": self._client_timeout}
            if self.proxy:
                client_kwargs["proxy"] = self.proxy
            self._http_client = httpx.Client(**client_kwargs)
            self._closed = False
        logger.info(
            "SheerID switched to another proxy after a network error (%s)",
            self._mask_proxy(self.proxy),
        )

    @staticmethod
    def parse_verification_id(url: str) -> Optional[str]:
        """Extract verificationId from a SheerID URL."""
        import re

        match = re.search(r"verificationId=([a-f0-9]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def _error_ids(data: object) -> list:
        """Return the ``errorIds`` of a SheerID response as a list.

        SheerID does not always set ``currentStep`` to ``"error"`` when a step
        is rejected. The observed CAPTCHA failure keeps
        ``currentStep: "collectStudentPersonalInfo"`` and reports the problem
        only through ``errorIds: ["invalidCaptchaToken"]``. Callers must
        therefore look at ``errorIds`` first, not at ``currentStep``.
        """
        if not isinstance(data, dict):
            return []
        error_ids = data.get("errorIds") or []
        if isinstance(error_ids, str):
            error_ids = [error_ids]
        if not isinstance(error_ids, (list, tuple)):
            return []
        return [str(error_id) for error_id in error_ids if error_id]

    @staticmethod
    def _is_captcha_error(data: object) -> bool:
        """Return True when a SheerID response reports a rejected CAPTCHA token.

        Detection is based on ``errorIds`` (case-insensitive) so it works for
        both response shapes SheerID uses: ``currentStep == "error"`` and the
        step-local rejection where ``currentStep`` is still the submitted step.
        """
        return any(
            "captcha" in error_id.lower()
            for error_id in BaseSheerIDVerifier._error_ids(data)
        )

    def _log_captcha_rejection(self, data: object) -> None:
        """Log a SheerID CAPTCHA rejection with solver state (no secrets)."""
        state = self.describe_captcha_state()
        logger.error(
            "SheerID rejected the CAPTCHA token (errors=%s, currentStep=%s, "
            "token_source=%s, solver=%s, solver_status=%s, task_type=%s)",
            ",".join(self._error_ids(data)) or "unknown",
            data.get("currentStep") if isinstance(data, dict) else "?",
            state["token_source"],
            state["solver_service"] or "(none)",
            state["solver_last_status"] or "unknown",
            state["solver_last_task_type"] or "unknown",
        )

    def _require_open_attempt(self) -> None:
        if self._captcha_rejected:
            raise ValueError("Attempt stopped after SheerID rejected the CAPTCHA submission.")

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[object, int]:
        """Submit once. A rejection is authoritative, not a reason to spend again."""
        self._require_open_attempt()
        payload = body if isinstance(body, dict) else None
        metadata = payload.get("metadata") if payload else None
        carries_token = bool(payload and payload.get("captchaToken"))
        if carries_token:
            if self._captcha_submission_started:
                raise ValueError("This attempt already submitted a CAPTCHA token; not resubmitting.")
            # Mark before I/O: a timeout may happen after the server received it.
            self._captcha_submission_started = True
        if isinstance(metadata, dict) or carries_token:
            stage = "Submitting information to SheerID"
        elif url.endswith("/step/completeDocUpload"):
            stage = "Finalizing the document submission with SheerID"
        elif url.endswith("/step/docUpload"):
            stage = "Requesting document upload details from SheerID"
        elif method == "GET":
            stage = "Checking the review status with SheerID"
        else:
            stage = "Contacting SheerID"
        report(f"{stage}; waiting for its response.")
        try:
            data, status = self._send_request(method, url, body, timeout)
        except httpx.RequestError as exc:
            raise RuntimeError(f"{stage}: no confirmed response ({type(exc).__name__})") from exc
        # Retry hygiene: terminal intake decisions end this verification.
        # fraudRulesReject scores identity+IP+fingerprint when the personal
        # info is persisted — before any document is read;
        # verificationLimitExceeded is a per-user program cap;
        # docReviewLimitExceeded follows two DOCUMENT_LIKELY_FRAUD rejections.
        # Retrying any of them on the same verificationId only burns credit.
        try:
            ids = set(self._error_ids(data)) if isinstance(data, dict) else set()
            blob = str(data)
            terminal = {
                "fraudRulesReject",
                "verificationLimitExceeded",
                "docReviewLimitExceeded",
            }
            hit = ids & terminal or {code for code in terminal if code in blob}
            if hit:
                self.burned = True
                if getattr(self, "verification_id", None):
                    self._burned_ids.add(self.verification_id)
                logger.warning(
                    "verificationId %s marked as burned (%s)",
                    self.verification_id,
                    ",".join(sorted(hit)),
                )
        except Exception:
            pass
        self._captcha_rejected = self._is_captcha_error(data)
        if self._captcha_rejected:
            self._captcha_accepted_by_sheerid = False
            self._rejection_details = {
                "http_status": status,
                "token_submitted": carries_token,
                "current_step": data.get("currentStep"),
                "error_ids": self._error_ids(data),
            }
            self._log_captcha_rejection(data)
        elif (
            200 <= status < 300
            and isinstance(data, dict)
            and data.get("currentStep") in ("sso", "docUpload", "pending", "success")
            and not self._error_ids(data)
            and carries_token
        ):
            # No error at all on a request that carried a token.
            self._captcha_accepted_by_sheerid = True

        return data, status

    def _finish_submission(self, url: str) -> Dict:
        """An upload alone does not prove the service accepted the submission."""
        return self._complete_document_upload(url)

    def _submission_result(self, data: Dict) -> Dict:
        """Build the result of a validated completeDocUpload response."""
        pending = data["currentStep"] == "pending"
        return {
            "success": True,  # submission succeeded; `pending` distinguishes review
            "pending": pending,
            "message": "Document submitted, awaiting review" if pending else "Verification approved",
            "verification_id": self.verification_id,
            "previous_verification_id": self.previous_verification_id,
            "session_replaced": bool(self.previous_verification_id),
            "session_note": self.session_replacement_reason,
            "redirect_url": data.get("redirectUrl"),
            "status": data,
        }

    TRANSIENT_PROXY_STATUSES = frozenset({502, 503, 504, 520, 521, 522, 523, 524})

    def _reopen_browser_on_fresh_proxy(self) -> bool:
        """Закрыть браузер и открыть его заново на новой sticky-сессии прокси (в том же штате)."""
        import uuid

        old_browser = getattr(self, "_browser", None)
        headless = bool(getattr(old_browser, "headless", False))
        self._browser = None
        if old_browser is not None:
            try:
                old_browser.close()
            except Exception:
                pass
        if not getattr(self, "lock_session", False):
            self.session_id = uuid.uuid4().hex
        self.exit_ip = None
        self._last_exit_ip_check_ts = 0.0
        self._apply_session_proxy()
        return self.open_browser(headless=headless)

    def _send_request(
        self,
        method: str,
        url: str,
        body: Optional[Dict] = None,
        timeout: Optional[float] = None,
        use_network_retry: bool = True,
    ) -> Tuple[object, int]:
        """Perform the raw HTTP request and decode the JSON payload."""
        step_name = ""
        if "collectStudentPersonalInfo" in url:
            step_name = "collectStudentPersonalInfo"
        elif "emailLoop" in url:
            step_name = "emailLoop"
        if method.upper() != "GET":
            self._checked_step = None
            self._checked_step_ts = 0.0
        if not self.check_exit_ip_stable(
            force=(method.upper() == "POST" and bool(step_name))
        ):
            raise RuntimeError("exit IP changed; aborting")
        if getattr(self, "_attempt_start_ua", "") and getattr(self, "profile", None) is not None:
            if self.profile.user_agent != self._attempt_start_ua:
                raise RuntimeError("User-Agent changed between layers")
        if getattr(self, "profile", None) is None:
            raise RuntimeError("No open attempt: call _new_attempt first")
        if "emailLoop" in url:
            start_ua = getattr(self, "_attempt_start_ua", "")
            if start_ua and self.profile.user_agent != start_ua:
                logger.error(
                    "ERROR: identity User-Agent changed between attempt start "
                    "(%s) and emailLoop (%s)",
                    start_ua,
                    self.profile.user_agent,
                )
        if (
            method.upper() == "POST"
            and step_name
            and getattr(self, "_browser_required", False)
            and self._browser is None
        ):
            raise RuntimeError(
                f"The browser closed before the {step_name} step. "
                "Not sending it from the HTTP client: its User-Agent and "
                "cookies differ from the page SheerID already saw."
            )
        # The two browser-checked steps go out from inside the open page, so
        # the browser supplies its own cookies and request headers.
        if (
            method.upper() == "POST"
            and self._browser is not None
            and step_name
        ):
            def _do_browser_post() -> Tuple[object, int]:
                if "collectStudentPersonalInfo" in url and self.captcha_token:
                    if hasattr(self._browser, "ensure_origin"):
                        self._browser.ensure_origin(url)
                    self._browser.inject_captcha_token(self.captcha_token)
                before_ts = time.perf_counter()
                res_data, res_status = self._browser.post_json(url, body)
                logger.info(
                    "Browser step %s took %.1fs (HTTP %s)",
                    url.rsplit("/", 1)[-1],
                    time.perf_counter() - before_ts,
                    res_status,
                )
                return res_data, res_status

            last_post_exc: Optional[Exception] = None
            data: object = {}
            status: int = 0
            try:
                data, status = _do_browser_post()
            except Exception as exc:
                last_post_exc = exc

            # Если пир прокси оборвал соединение (522/502/504 или транспортная ошибка),
            # пробуем один раз переоткрыть браузер на новом пире и проверить статус сессии.
            should_recover = (
                use_network_retry
                and bool(getattr(self, "proxy", ""))
                and (
                    last_post_exc is not None
                    or status in self.TRANSIENT_PROXY_STATUSES
                )
            )
            if should_recover:
                logger.warning(
                    "Браузерный шаг %s оборвался (%s); переоткрываю браузер на новом пире прокси",
                    step_name,
                    last_post_exc if last_post_exc is not None else f"HTTP {status}",
                )
                try:
                    self._reopen_browser_on_fresh_proxy()
                    # Сначала проверяем состояние у SheerID: вдруг первый POST успел дойти до обрыва.
                    try:
                        state, st_status = self._verification_state()
                    except Exception:
                        state, st_status = None, None
                    if st_status == 200 and isinstance(state, dict):
                        cur = state.get("currentStep")
                        if cur and cur != step_name:
                            logger.info(
                                "После смены пира шаг %s уже продвинулся до %s; повторный POST не нужен",
                                step_name,
                                cur,
                            )
                            return state, 200
                    return _do_browser_post()
                except Exception as rec_exc:
                    logger.error(
                        "Не удалось восстановить браузерный шаг %s на новом пире: %s",
                        step_name,
                        rec_exc,
                    )
                    if last_post_exc is not None:
                        raise last_post_exc
                    return data, status

            if last_post_exc is not None:
                raise last_post_exc
            return data, status
        extra = {"Content-Type": "application/json"}
        if getattr(self, "_display_url", None):
            extra["referer"] = self._display_url
        headers = sheerid_headers.build_headers(self.profile, extra)
        if "collectStudentPersonalInfo" in url or "emailLoop" in url:
            _step = (
                "collectStudentPersonalInfo"
                if "collectStudentPersonalInfo" in url
                else "emailLoop"
            )
            logger.info(
                "Attempt %d start %s: user-agent=%s "
                "sec-ch-ua=%s sec-ch-ua-platform=%s verificationId=%s",
                self.attempt_no,
                _step,
                self.profile.user_agent,
                self.profile.sec_ch_ua,
                self.profile.sec_ch_ua_platform,
                self.verification_id,
            )
        delay = sheerid_headers.request_delay()
        for attempt in (1, 2):
            if delay:
                time.sleep(random.uniform(delay * 0.5, delay * 1.5))
            try:
                started = time.perf_counter()
                response = self.http_client.request(
                    method=method,
                    url=url,
                    json=body,
                    headers=headers,
                    timeout=timeout or 30.0,
                )
                elapsed = time.perf_counter() - started
                if method.upper() == "GET":
                    logger.info(
                        "GET %s took %.1fs (HTTP %s)",
                        url,
                        elapsed,
                        response.status_code,
                    )
                elif elapsed >= 5.0:
                    # A slow step is the first thing to look at when one
                    # verification takes minutes; fast calls stay out of the log.
                    logger.info(
                        "Slow SheerID call: %s %s took %.1fs (HTTP %s)",
                        method,
                        url.rsplit("/", 1)[-1],
                        elapsed,
                        response.status_code,
                    )
                try:
                    data = response.json()
                except Exception:
                    data = response.text
                return data, response.status_code
            except httpx.TimeoutException as e:
                logger.error("SheerID request timed out: %s", e)
                if attempt == 1:
                    logger.info(
                        "Raising timeout to 90s and retrying the same request "
                        "on the same identity"
                    )
                    timeout = 90.0
                    continue
                raise
            except httpx.RequestError as e:
                logger.error("SheerID request failed: %s", e)
                if attempt == 1 and use_network_retry:
                    # Network failure: keep the whole identity, rotate only the
                    # proxy and rebuild the client with it.
                    before_ua = self.profile.user_agent
                    before_vid = self.verification_id
                    before_request = url.rsplit("/", 1)[-1]
                    self._network_retry()
                    extra = {"Content-Type": "application/json"}
                    if getattr(self, "_display_url", None):
                        extra["referer"] = self._display_url
                    headers = sheerid_headers.build_headers(self.profile, extra)
                    logger.info(
                        "keeping identity: ua=%s verificationId=%s",
                        self.profile.user_agent,
                        self.verification_id,
                    )
                    logger.info(
                        "Retry in _send_request: request=%s reason=%s "
                        "ua_before=%s ua_after=%s "
                        "verificationId_before=%s verificationId_after=%s",
                        before_request,
                        e,
                        before_ua,
                        self.profile.user_agent,
                        before_vid,
                        self.verification_id,
                    )
                    continue
                raise
            except Exception as e:
                logger.error("SheerID request failed: %s", e)
                raise

    def _upload_to_s3(self, upload_url: str, content: bytes, mime_type: str) -> bool:
        """Upload file bytes to a pre-signed upload URL.

        SheerID's contract: PUT the raw bytes to the returned ``uploadUrl`` and
        set ``Content-Type`` to the MIME type the document was registered with.
        """
        self._require_open_attempt()
        report("Uploading the document; verification has not been approved.")
        self._last_upload_status = None
        try:
            headers = {
                "Content-Type": mime_type,
                "Content-Length": str(len(content)),
            }
            response = self.http_client.put(
                upload_url, content=content, headers=headers, timeout=60.0
            )
            self._last_upload_status = response.status_code
            if not 200 <= response.status_code < 300:
                logger.error(
                    "Document storage rejected the upload: HTTP %s",
                    response.status_code,
                )
            return 200 <= response.status_code < 300
        except Exception as e:
            logger.error("S3 upload failed: %s", e)
            return False

    def _verification_failure(self, error: object) -> Dict:
        """Build a failure result that separates solver and SheerID outcomes.

        A solver can return a token while SheerID still answers
        ``invalidCaptchaToken``. The result exposes both stages so handlers and
        logs do not present "solver returned a token" as "verification passed".
        """
        message = str(error)
        captcha_rejected = self._captcha_rejected
        result = {
            "success": False,
            "message": message,
            "verification_id": self.verification_id,
            "previous_verification_id": self.previous_verification_id,
            "session_replaced": bool(self.previous_verification_id),
            "session_note": self.session_replacement_reason,
            "captcha_state": self.describe_captcha_state(),
            "captcha_rejected": captcha_rejected,
            "rejection_details": self._rejection_details if captcha_rejected else {},
        }
        if isinstance(error, SheerIDStepError):
            result["step_error"] = error.to_dict()
        return result

    def _check_step_error(self, data: object, step_name: str) -> None:
        """Raise if a SheerID step response contains an error.

        SheerID may reject a step while leaving ``currentStep`` set to the
        submitted step (for example ``collectStudentPersonalInfo`` with
        ``errorIds: ["invalidCaptchaToken"]``), so the presence of
        ``errorIds`` is authoritative.
        """
        error_ids = self._error_ids(data)
        if isinstance(data, dict) and (
            data.get("currentStep") == "error" or error_ids
        ):
            msg = ", ".join(error_ids) if error_ids else "Unknown error"
            system_message = data.get("systemErrorMessage")
            error = SheerIDStepError(
                f"{step_name} error: {msg}"
                + (f" ({system_message})" if system_message else ""),
                step=step_name,
                error_ids=error_ids,
                current_step=data.get("currentStep"),
                system_error_message=system_message,
                body_excerpt=self._body_excerpt(data),
            )
            raise error

    def fetch_verification_status(self, verification_id: str) -> Tuple[object, int]:
        """Fetch current verification status from my.sheerid.com."""
        return self._request(
            "GET",
            f"{self.my_sheerid_url}/rest/v2/verification/{verification_id}",
        )

    @staticmethod
    def extract_reward_code(status_data: object) -> Optional[str]:
        """Extract reward code from verification status response."""
        if not isinstance(status_data, dict):
            return None
        return status_data.get("rewardCode") or (
            status_data.get("rewardData") or {}
        ).get("rewardCode")

# Run the internal determinism check once at import time.
BaseSheerIDVerifier._self_check()
