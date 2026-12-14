"""Real Chromium session for the SheerID submit steps.

The HTTP client is still used for status reads and document upload. The two
steps that SheerID checks against the browser (``collectStudentPersonalInfo``
and ``emailLoop``) are sent from inside the open page, so the browser makes the
cookie, the User-Agent and the request headers itself.

One context is opened per ``verificationId`` and is closed by the caller.
"""
import json
import logging
import os
import random
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

logger = logging.getLogger(__name__)


class _PrivacyFilter(logging.Filter):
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

# Viewport choices for one attempt (selected at random, never a single fixed value).
VIEWPORT_OPTIONS = [
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
    {"width": 1366, "height": 768},
]
VIEWPORTS = VIEWPORT_OPTIONS
VIEWPORT_CHOICES = VIEWPORT_OPTIONS

LOCALE = "en-US"

# Timezone choices keyed by IP geo bucket. Resolved at runtime from ipinfo.
TIMEZONE_BY_REGION = {
    "east": "America/New_York",
    "central": "America/Chicago",
    "west": "America/Los_Angeles",
}
TIMEZONES = list(TIMEZONE_BY_REGION.values())

# US state -> IANA timezone (used to match browser timezone to the school).
STATE_TIMEZONE = {
    "al": "America/Chicago", "ak": "America/Anchorage", "az": "America/Phoenix",
    "ar": "America/Chicago", "ca": "America/Los_Angeles", "co": "America/Denver",
    "ct": "America/New_York", "de": "America/New_York", "fl": "America/New_York",
    "ga": "America/New_York", "hi": "Pacific/Honolulu", "id": "America/Boise",
    "il": "America/Chicago", "in": "America/Indiana/Indianapolis",
    "ia": "America/Chicago", "ks": "America/Chicago", "ky": "America/New_York",
    "la": "America/Chicago", "me": "America/New_York", "md": "America/New_York",
    "ma": "America/New_York", "mi": "America/Detroit", "mn": "America/Chicago",
    "ms": "America/Chicago", "mo": "America/Chicago", "mt": "America/Denver",
    "ne": "America/Chicago", "nv": "America/Los_Angeles", "nh": "America/New_York",
    "nj": "America/New_York", "nm": "America/Denver", "ny": "America/New_York",
    "nc": "America/New_York", "nd": "America/Chicago", "oh": "America/New_York",
    "ok": "America/Chicago", "or": "America/Los_Angeles", "pa": "America/New_York",
    "ri": "America/New_York", "sc": "America/New_York", "sd": "America/Chicago",
    "tn": "America/Chicago", "tx": "America/Chicago", "ut": "America/Denver",
    "vt": "America/New_York", "va": "America/New_York", "wa": "America/Los_Angeles",
    "wv": "America/New_York", "wi": "America/Chicago", "wy": "America/Denver",
    "dc": "America/New_York",
}

def timezone_for_state(state: str) -> str:
    """Return an IANA timezone for a US state code, or empty string."""
    return STATE_TIMEZONE.get((state or "").strip().lower(), "")


def pick_viewport() -> Dict[str, int]:
    return dict(random.choice(VIEWPORT_OPTIONS))


# Realistic Windows desktop profiles. One is chosen per attempt so the
# fingerprint is not identical every run.
DEVICE_PROFILES = [
    {"cores": 4, "memory": 8, "vendor": "Intel", "gpu": "Intel(R) UHD Graphics 620", "w": 1366, "h": 768},
    {"cores": 8, "memory": 8, "vendor": "Intel", "gpu": "Intel(R) UHD Graphics 630", "w": 1536, "h": 864},
    {"cores": 8, "memory": 16, "vendor": "Intel", "gpu": "Intel(R) Iris(R) Xe Graphics", "w": 1920, "h": 1080},
    {"cores": 12, "memory": 16, "vendor": "NVIDIA", "gpu": "NVIDIA GeForce GTX 1650", "w": 1920, "h": 1080},
    {"cores": 6, "memory": 8, "vendor": "AMD", "gpu": "AMD Radeon(TM) Graphics", "w": 1440, "h": 900},
    {"cores": 16, "memory": 16, "vendor": "NVIDIA", "gpu": "NVIDIA GeForce RTX 3060", "w": 2560, "h": 1440},
]


def pick_device_profile() -> Dict[str, int]:
    return dict(random.choice(DEVICE_PROFILES))


def timezone_for_region(region: str) -> str:
    raw = (region or "").strip()
    low = raw.lower()
    if low in TIMEZONE_BY_REGION:
        return TIMEZONE_BY_REGION[low]
    # Точное совпадение с известными IANA-зонами штатов США (без учёта регистра).
    known_iana = {tz.lower(): tz for tz in STATE_TIMEZONE.values()}
    if low in known_iana:
        return known_iana[low]
    if "phoenix" in low:
        return "America/Phoenix"
    if "denver" in low or "mountain" in low:
        return "America/Denver"
    if "boise" in low:
        return "America/Boise"
    if "detroit" in low:
        return "America/Detroit"
    if "indianapolis" in low:
        return "America/Indiana/Indianapolis"
    if "anchorage" in low or "alaska" in low:
        return "America/Anchorage"
    if "honolulu" in low or "hawaii" in low:
        return "Pacific/Honolulu"
    if "los_angeles" in low or "pacific" in low:
        return "America/Los_Angeles"
    if "chicago" in low or "central" in low:
        return "America/Chicago"
    return "America/New_York"


def human_pause(a, b):
    """Pause for an uneven amount of time between ``a`` and ``b``.

    ``a`` and ``b`` may be given in seconds or milliseconds; values larger
    than 10 are treated as milliseconds. The distribution is triangular so the
    wait is never perfectly uniform.
    """
    lo, hi = (a, b) if a <= 10 and b <= 10 else (a / 1000.0, b / 1000.0)
    if lo > hi:
        lo, hi = hi, lo
    mid = (lo + hi) / 2.0
    time.sleep(random.triangular(lo, hi, mid))


def _url_origin(url: Optional[str]) -> str:
    """Вернуть origin URL в формате ``scheme://netloc`` или пустую строку."""
    if not url:
        return ""
    try:
        parts = urlsplit(str(url).strip())
    except Exception:
        return ""
    scheme = (parts.scheme or "").lower()
    netloc = (parts.netloc or "").lower()
    if scheme not in ("http", "https") or not netloc:
        return ""
    return f"{scheme}://{netloc}"


def playwright_proxy(proxy: str) -> Optional[Dict[str, str]]:
    """Turn ``http://user:pass@host:port`` into a Playwright proxy dict.

    The browser must use the same exit IP as the HTTP client. SheerID's risk
    rules reject a datacenter IP, so the browser steps fail without it.
    """
    value = (proxy or "").strip()
    if not value:
        return None
    server = value
    username = ""
    password = ""
    if "://" in server:
        scheme, rest = server.split("://", 1)
        server = f"{scheme}://{rest}"
    after_scheme = server.split("://", 1)[-1]
    if "@" in after_scheme:
        auth, host = after_scheme.rsplit("@", 1)
        if ":" in auth:
            username, password = auth.split(":", 1)
        else:
            username = auth
        # httpx unquotes the URL before it builds the auth header, so the
        # browser must receive the same clear text. A proxy password with
        # ``@`` or ``:`` only works when it is sent as ``%40`` or ``%3A``.
        username = unquote(username)
        password = unquote(password)
        prefix = server.split("://", 1)[0] + "://" if "://" in server else ""
        server = f"{prefix}{host}"
    config = {"server": server}
    if username:
        config["username"] = username
    if password:
        config["password"] = password
    return config


# Fallback Chrome version for the Windows UA override; the real binary version
# is probed at runtime via CDP Browser.getVersion (see open()).
CHROME_FALLBACK_VERSION = "159.0.8154.58"

# Mise-browser (Oct 2026 update): the rrk=46 fix that actually worked was the
# NATIVE Chrome User-Agent on accounts.google.com — a synthetic/standardized
# desktop UA routes Google into the full Botguard platform check. Native mode
# keeps wire headers and the JS fingerprint identical (Linux Chrome here);
# set SHEERID_NATIVE_UA=0 to restore the Windows override.
NATIVE_UA = os.getenv("SHEERID_NATIVE_UA", "1").strip().lower() not in ("0", "false", "off")


def _windows_ua(full_version: str) -> str:
    major = (full_version or CHROME_FALLBACK_VERSION).split(".")[0]
    return (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/%s.0.0.0 Safari/537.36" % major
    )


def _rewrite_flow_route(route) -> None:
    """Rewrite GlifWebSignIn -> WebLiteSignIn so Google serves the lightweight
    sign-in flow without the full Botguard platform check (the rrk=46 trap)."""
    try:
        url = route.request.url or ""
        if "GlifWebSignIn" in url:
            new_url = url.replace("GlifWebSignIn", "WebLiteSignIn")
            logger.info("flowName rewrite applied: %s", new_url)
            route.continue_(url=new_url)
            return
        logger.debug("flowName route passthrough: %s", url)
    except Exception:
        pass
    try:
        route.continue_()
    except Exception:
        pass


# A generic init script: no hardcoded version numbers. The version is read
# from the browser's own user agent at runtime.
IDENTITY_SCRIPT = r"""
(() => {
  try {
    const ua = navigator.userAgent || '';
    const m = ua.match(/Chrome\/(\d+)/);
    const version = m ? m[1] : '159';
    const isMac = /Mac/i.test(ua);
    const isLinux = /Linux/i.test(ua) && !/Android/i.test(ua);
    const platformName = isMac ? 'macOS' : (isLinux ? 'Linux' : 'Windows');
    const navPlatform = isMac ? 'MacIntel' : (isLinux ? 'Linux x86_64' : 'Win32');
    const platformVersion = isMac ? '14.0.0' : (isLinux ? '6.1.0' : '10.0.0');
    const nativeUaData = navigator.userAgentData;
    const nativeBrands =
      nativeUaData && Array.isArray(nativeUaData.brands) && nativeUaData.brands.length
        ? nativeUaData.brands.map((b) => ({ brand: b.brand, version: String(b.version) }))
        : null;
    const brands = nativeBrands || [
      { brand: 'Google Chrome', version: version },
      { brand: 'Not/A)Brand', version: '8' },
      { brand: 'Chromium', version: version }
    ];
    const uaData = {
      brands: brands,
      platform: platformName,
      mobile: false,
      getHighEntropyValues: async () => ({
        brands: brands,
        fullVersionList: brands,
        platform: platformName,
        platformVersion: platformVersion,
        mobile: false,
        architecture: 'x86',
        bitness: '64',
        model: '',
        uaFullVersion: version + '.0.0.0'
      })
    };
    const define = (name, getter) => {
      try {
        Object.defineProperty(Navigator.prototype, name, { get: getter, configurable: true });
      } catch (e) {}
    };
    define('userAgentData', () => uaData);
    define('platform', () => navPlatform);
    define('language', () => 'en-US');
    define('languages', () => ['en-US', 'en']);
    const profile = window.__deviceProfile || { cores: 8, memory: 8, gpu: 'Intel(R) UHD Graphics 630' };
    define('hardwareConcurrency', () => profile.cores || 8);
    define('deviceMemory', () => profile.memory || 8);
    define('maxTouchPoints', () => 0);
    define('vendor', () => 'Google Inc.');
    // plugins: empty list is what a stock Chrome shows for PDF-only installs
    try {
      const fakePlugins = { length: 0, item: () => null, namedItem: () => null, refresh: () => {} };
      Object.defineProperty(Navigator.prototype, 'plugins', { get: () => fakePlugins, configurable: true });
      Object.defineProperty(Navigator.prototype, 'mimeTypes', { get: () => fakePlugins, configurable: true });
    } catch (e) {}
    // webdriver must be false, not undefined, on a real Chrome
    try {
      Object.defineProperty(Navigator.prototype, 'webdriver', { get: () => false, configurable: true });
    } catch (e) {}
    // chrome object closer to a normal desktop Chrome
    if (!window.chrome) window.chrome = {};
    if (!window.chrome.runtime) {
      window.chrome.runtime = { connect: function(){}, sendMessage: function(){} };
    }
    if (!window.chrome.app) window.chrome.app = { isInstalled: false };
    if (!window.chrome.csi) window.chrome.csi = function() { return {}; };
    if (!window.chrome.loadTimes) window.chrome.loadTimes = function() { return {}; };
    // screen matches the chosen window, minus a normal taskbar
    try {
      const w = (window.__deviceProfile && window.__deviceProfile.w) || screen.width || 1920;
      const h = (window.__deviceProfile && window.__deviceProfile.h) || screen.height || 1080;
      Object.defineProperty(screen, 'width', { get: () => w });
      Object.defineProperty(screen, 'height', { get: () => h });
      Object.defineProperty(screen, 'availWidth', { get: () => w });
      Object.defineProperty(screen, 'availHeight', { get: () => h - 40 });
      Object.defineProperty(screen, 'colorDepth', { get: () => 24 });
      Object.defineProperty(screen, 'pixelDepth', { get: () => 24 });
    } catch (e) {}
    // window outer dimensions must agree with the viewport; a maximized
    // window over a small viewport is a classic automation tell
    try {
      Object.defineProperty(window, 'outerWidth', {
        get: () => window.innerWidth || 1920,
        configurable: true
      });
      Object.defineProperty(window, 'outerHeight', {
        get: () => (window.innerHeight || 1080) + 89,
        configurable: true
      });
    } catch (e) {}
    // notifications permission looks like a fresh profile
    try {
      const perms = navigator.permissions;
      if (perms && perms.query) {
        const orig = perms.query.bind(perms);
        perms.query = (params) => {
          if (params && params.name === 'notifications') {
            return Promise.resolve({ state: 'prompt', onchange: null });
          }
          return orig(params);
        };
      }
    } catch (e) {}
    // drop Playwright CDC leftovers if present
    try {
      for (const key of Object.keys(window)) {
        if (key.indexOf('cdc_') === 0) delete window[key];
      }
    } catch (e) {}
    // WebGL: masked + unmasked values must agree, on both WebGL1 and WebGL2.
    try {
      const profile = window.__deviceProfile || {};
      const vendor = profile.vendor || 'Intel';
      const gpu = profile.gpu || 'Intel(R) UHD Graphics 630';
      const unmaskedVendor = 'Google Inc. (' + vendor + ')';
      const unmaskedRenderer = 'ANGLE (' + vendor + ', ' + gpu + ' Direct3D11 vs_5_0 ps_5_0, D3D11)';
      const patch = (proto) => {
        if (!proto || !proto.getParameter) return;
        const orig = proto.getParameter;
        proto.getParameter = function (param) {
          if (param === 37445) return unmaskedVendor;      // UNMASKED_VENDOR_WEBGL
          if (param === 37446) return unmaskedRenderer;    // UNMASKED_RENDERER_WEBGL
          if (param === 7936) return 'WebKit';             // VENDOR
          if (param === 7937) return 'WebKit WebGL';       // RENDERER
          return orig.call(this, param);
        };
        const origExt = proto.getExtension;
        if (origExt) {
          proto.getExtension = function (name) {
            if (name === 'WEBGL_debug_renderer_info') {
              return { UNMASKED_VENDOR_WEBGL: 37445, UNMASKED_RENDERER_WEBGL: 37446 };
            }
            return origExt.call(this, name);
          };
        }
      };
      patch(WebGLRenderingContext.prototype);
      if (typeof WebGL2RenderingContext !== 'undefined') {
        patch(WebGL2RenderingContext.prototype);
      }
    } catch (e) {}
  } catch (e) {}
})();
"""


def open_ctx(
    verification_id: str,
    url: Optional[str] = None,
    headless: bool = False,
    proxy: str = "",
    viewport: Optional[Dict[str, int]] = None,
    timezone_id: Optional[str] = None,
    profile_dir: Optional[str] = None,
):
    """Open one independent Chromium context for one verificationId.

    The page goes to the real offer URL, unchanged. When ``url`` is omitted,
    the public SheerID verify URL for the id is used. The context uses a random
    viewport, locale en-US and a timezone chosen for the IP geo. ``proxy``
    sends the browser through the same proxy as the HTTP client. Returns
    ``SheerIDBrowser`` or raises when Chromium cannot start.
    """
    if not url:
        url = (
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}"
        )
    return SheerIDBrowser(
        verification_id=verification_id,
        url=url,
        headless=headless,
        proxy=proxy,
        viewport=viewport,
        timezone_id=timezone_id,
        profile_dir=profile_dir,
    )


class BrowserUnavailable(RuntimeError):
    """Chromium could not start; the caller can fall back to HTTP."""


class SheerIDBrowser:
    """One Chromium context and page for one verificationId."""

    def __init__(
        self,
        verification_id: str,
        url: str,
        headless: bool = False,
        proxy: str = "",
        viewport: Optional[Dict[str, int]] = None,
        timezone_id: Optional[str] = None,
        profile_dir: Optional[str] = None,
    ):
        self.verification_id = verification_id
        self.url = url
        self.headless = headless
        self.proxy = proxy
        self.profile_dir = (profile_dir or "").strip()
        self._persistent = False
        self.device_profile = pick_device_profile()
        self.viewport = viewport or {
            "width": self.device_profile["w"],
            "height": self.device_profile["h"],
        }
        self.timezone_id = timezone_id or "America/New_York"
        self._pw = None
        self._browser = None
        self._context = None
        self.page = None
        self.user_agent = ""
        self.cookies: list = []
        self._last_url = ""
        self._wire_headers: Dict[str, str] = {}
        self.creation_mode = "reused" if "verificationId" in (url or "") else "created"

    def open(self) -> "SheerIDBrowser":
        # Playwright Sync API не может стартовать при активном или привязанном event loop потока.
        try:
            import asyncio

            try:
                asyncio.get_running_loop()
            except RuntimeError:
                from utils.playwright_sync import clear_thread_event_loop

                clear_thread_event_loop()
            else:
                raise BrowserUnavailable(
                    "Playwright Sync API cannot start inside a running asyncio event loop"
                )
        except BrowserUnavailable:
            raise
        except Exception:
            pass
        try:
            # patchright is a drop-in Playwright fork that hides CDP runtime
            # artifacts (the Runtime.enable leak). omaweb#711/#766 and the
            # greekr4 playwright-bot-bypass matrix both point at runtime/CDP
            # tells for the Google rrk=46 rejection.
            try:
                from patchright.sync_api import sync_playwright

                pw_backend = "patchright"
            except ImportError:
                from playwright.sync_api import sync_playwright

                pw_backend = "playwright"
        except Exception as exc:
            raise BrowserUnavailable(
                "Playwright is not installed; run pip install playwright and "
                "playwright install chromium"
            ) from exc
        try:
            self._pw = sync_playwright().start()
            logger.info("Playwright backend: %s", pw_backend)
            launch_kwargs = {
                "headless": self.headless,
                # Playwright adds --enable-automation by default. That flag is
                # the main "controlled by automated software" tell.
                "ignore_default_args": ["--enable-automation"],
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-infobars",
                    "--start-maximized",
                    "--lang=en-US",
                    "--disable-features=IsolateOrigins,site-per-process",
                    "--disable-site-isolation-trials",
                ],
            }
            proxy_config = playwright_proxy(self.proxy)
            if proxy_config:
                launch_kwargs["proxy"] = proxy_config
                logger.info("Browser proxy enabled: server=%s", proxy_config["server"])
            # Prefer a Windows Chrome UA. Linux UAs are uncommon for student
            # verifications and are an extra fraud signal. The major version is
            # aligned with the real Chrome binary (probed via CDP below) so
            # User-Agent, sec-ch-ua and client-hint metadata never disagree —
            # a mismatch is what routes Google to the full Botguard check
            # (flowName=GlifWebSignIn) and yields the rrk=46 rejection.
            context_kwargs = {
                "viewport": self.viewport,
                "locale": LOCALE,
                "timezone_id": self.timezone_id,
            }
            import platform as _platform
            win_ua = _windows_ua(CHROME_FALLBACK_VERSION)
            use_windows_override = (
                _platform.system() == "Linux" and not NATIVE_UA
            )
            if use_windows_override:
                context_kwargs["user_agent"] = win_ua
            logger.info(
                "User-Agent mode: %s",
                "windows override (%s)" % win_ua
                if use_windows_override
                else "native browser UA (no override)",
            )
            # A persistent profile makes Google recognise the device on the
            # next run; returning devices get fewer challenges (pydoll /
            # hexium practice). Any failure falls back to a fresh context.
            if self.profile_dir:
                try:
                    persistent_kwargs = dict(launch_kwargs)
                    persistent_kwargs.update(context_kwargs)
                    self._context = self._pw.chromium.launch_persistent_context(
                        self.profile_dir, channel="chrome", **persistent_kwargs
                    )
                    self._persistent = True
                    self._browser = self._context.browser
                    logger.info("Persistent profile in use: %s", self.profile_dir)
                except Exception as exc:
                    logger.warning(
                        "Persistent profile failed (%s); falling back to a fresh context",
                        exc,
                    )
                    self._context = None
            if self._context is None:
                # Сначала пробуем настоящий Chrome (меньше срабатываний антибота Google),
                # при его отсутствии откатываемся на встроенный Chromium.
                try:
                    self._browser = self._pw.chromium.launch(channel="chrome", **launch_kwargs)
                except Exception as chrome_exc:
                    logger.warning(
                        "Не удалось запустить Chrome (откат на Chromium): %s",
                        chrome_exc,
                    )
                    self._browser = self._pw.chromium.launch(**launch_kwargs)
                self._context = self._browser.new_context(**context_kwargs)
            # Google poisons its auth cookies (__Host-GAPS / OTZ) after the
            # first rrk=46 rejection; every later login short-circuits to the
            # rejection page until the cookies are purged. A persistent
            # profile keeps the saved Google session between runs, so its
            # store is left intact; login_google purges and retries once if
            # the stored session turns out to be poisoned. Fresh contexts
            # are purged as before.
            if not self._persistent:
                try:
                    self._context.clear_cookies()
                    logger.info("Cookie store purged on open")
                except Exception as exc:
                    logger.warning("Cookie purge failed: %s", exc)
            # Force the lightweight sign-in flow on every google.com auth
            # request, including server-driven redirects back to GlifWebSignIn.
            # Regex instead of a glob: the glob missed the redirected first
            # navigation (prod4 log still showed GlifWebSignIn on initial goto).
            try:
                self._context.route(
                    re.compile(r"^https?://[^/]*google\.com/"),
                    _rewrite_flow_route,
                )
            except Exception as exc:
                logger.warning("flowName rewrite route skipped: %s", exc)
            # Прокси тарифицируется по трафику: картинки, видео и шрифты не
            # качаем. Регистрируется после google-route (выполняется первым);
            # остальное передаём fallback-ом в rewrite-обработчик.
            def _block_heavy(route) -> None:
                if route.request.resource_type in ("image", "media", "font"):
                    route.abort()
                    return
                try:
                    route.fallback()
                except Exception:
                    try:
                        route.continue_()
                    except Exception:
                        pass

            try:
                self._context.route("**/*", _block_heavy)
            except Exception as exc:
                logger.warning("resource-block route skipped: %s", exc)
            import json as _json
            profile_js = "window.__deviceProfile = " + _json.dumps(self.device_profile) + ";"
            self._context.add_init_script(profile_js)
            # Must run on the context before new_page(), so every page starts
            # with the same UA-Data, platform and language.
            if NATIVE_UA:
                # omaweb#711: Google rrk=46's even when a replaced getter
                # returns the real value — replacing the navigator getters is
                # itself the tell. Native Chrome is already self-consistent,
                # so skip the fake patches entirely (greekr4 insight: remove
                # fakes instead of adding them).
                logger.info("IDENTITY_SCRIPT skipped: native UA mode")
            else:
                self._context.add_init_script(IDENTITY_SCRIPT)
            logger.info(
                "Device profile: viewport=%sx%s cores=%s memory=%s gpu=%s",
                self.viewport["width"],
                self.viewport["height"],
                self.device_profile["cores"],
                self.device_profile["memory"],
                self.device_profile["gpu"],
            )
            existing_pages = list(getattr(self._context, "pages", []) or [])
            self.page = existing_pages[0] if existing_pages else self._context.new_page()
            # Синхронизируем HTTP-заголовки sec-ch-ua-platform с Windows UA через CDP,
            # чтобы на проводе не уходила пара Windows UA + sec-ch-ua-platform="Linux".
            # Major-версия берётся из реального бинарника (Browser.getVersion), чтобы
            # User-Agent, sec-ch-ua и metadata никогда не расходились — рассинхрон
            # версий отправляет Google на полный Botguard-чек и даёт rrk=46.
            if use_windows_override:
                try:
                    cdp = self._context.new_cdp_session(self.page)
                    product = ""
                    try:
                        product = (cdp.send("Browser.getVersion") or {}).get("product") or ""
                    except Exception:
                        product = ""
                    if not product.startswith("Chrome/"):
                        product = "Chrome/" + CHROME_FALLBACK_VERSION
                    full_version = product[len("Chrome/"):] or CHROME_FALLBACK_VERSION
                    major = full_version.split(".")[0] or "159"
                    cdp.send(
                        "Emulation.setUserAgentOverride",
                        {
                            "userAgent": _windows_ua(full_version),
                            "acceptLanguage": "en-US,en;q=0.9",
                            "platform": "Win32",
                            "userAgentMetadata": {
                                "brands": [
                                    {"brand": "Google Chrome", "version": major},
                                    {"brand": "Not/A)Brand", "version": "8"},
                                    {"brand": "Chromium", "version": major},
                                ],
                                "fullVersionList": [
                                    {"brand": "Google Chrome", "version": full_version},
                                    {"brand": "Not/A)Brand", "version": "8.0.0.0"},
                                    {"brand": "Chromium", "version": full_version},
                                ],
                                "fullVersion": full_version,
                                "platform": "Windows",
                                "platformVersion": "10.0",
                                "architecture": "x86",
                                "model": "",
                                "mobile": False,
                                "bitness": "64",
                                "wow64": False,
                            },
                        },
                    )
                except Exception as exc:
                    logger.warning("CDP userAgentMetadata override skipped: %s", exc)
            self.page.on("framenavigated", self._log_navigation)
            logger.info(
                "Browser context opened: verificationId=%s viewport=%sx%s "
                "locale=%s timezone=%s",
                self.verification_id,
                self.viewport["width"],
                self.viewport["height"],
                LOCALE,
                self.timezone_id,
            )
            response = None
            navigation_error = None
            target_origin = _url_origin(self.url)

            def capture_wire_headers(request) -> None:
                # Запоминаем реальные сетевые заголовки Chromium на целевом домене,
                # чтобы httpx и fallback-запросы отправляли точно такие же client hints.
                if self._wire_headers:
                    return
                try:
                    req_url = getattr(request, "url", "") or ""
                    if target_origin and _url_origin(req_url) != target_origin:
                        return
                    try:
                        hdrs = request.all_headers()
                    except Exception:
                        hdrs = request.headers
                    if not isinstance(hdrs, dict):
                        return
                    lowered = {str(k).lower(): str(v) for k, v in hdrs.items() if v}
                    if lowered.get("user-agent") or lowered.get("sec-ch-ua"):
                        self._wire_headers = lowered
                except Exception:
                    return

            self.page.on("request", capture_wire_headers)
            try:
                response = self.page.goto(
                    self.url, wait_until="domcontentloaded", timeout=90000
                )
            except Exception as exc:  # headed Chromium throws on empty 4xx/5xx
                navigation_error = exc
                logger.warning(
                    "Browser navigation raised %s at %s", type(exc).__name__, self.url
                )
                if "ERR_HTTP_RESPONSE_CODE_FAILURE" not in str(exc):
                    self.close()
                    raise BrowserUnavailable(f"Chromium did not start: {exc}") from exc
                # Headed Chromium surfaces an empty non-2xx body as a failure;
                # the page may still have rendered. Wait briefly, then continue.
                try:
                    self.page.wait_for_load_state("domcontentloaded", timeout=10000)
                except Exception:
                    pass
            finally:
                try:
                    self.page.remove_listener("request", capture_wire_headers)
                except Exception:
                    pass
            status = response.status if response is not None else None
            logger.info(
                "Browser navigated to offer URL: status=%s url=%s",
                status,
                self.page.url,
            )
            if navigation_error is not None and status is None:
                # Try to recover a status from the last response via the page.
                try:
                    status = self.page.evaluate(
                        "() => (window.performance && window.performance.getEntriesByType"
                        "('navigation')[0]?.responseStatus) || null"
                    )
                except Exception:
                    status = None
                logger.warning(
                    "Navigation error persisted; continuing with page.url=%s status=%s",
                    self.page.url,
                    status,
                )
            # Wait for the URL to stabilise and possibly contain a verificationId.
            self._wait_for_url_stable()
            self.user_agent = self.page.evaluate("navigator.userAgent")
            self.cookies = self._context.cookies()
            identity = self.read_identity()
            logger.info(
                "Browser identity: userAgent=%s brands=%s platform=%s "
                "cookies=%d url=%s",
                identity["user_agent"],
                identity["sec_ch_ua"],
                identity["sec_ch_ua_platform"],
                len(self.cookies),
                self.page.url,
            )
            self._last_url = self.page.url
            return self
        except Exception as exc:
            self.close()
            raise BrowserUnavailable(f"Chromium did not start: {exc}") from exc

    def _wait_for_url_stable(self, timeout_ms: int = 10000) -> None:
        if self.page is None:
            return
        deadline = time.time() + timeout_ms / 1000.0
        last = ""
        stable_for = 0
        while time.time() < deadline:
            try:
                current = self.page.url
            except Exception:
                break
            if current == last:
                stable_for += 1
                if stable_for >= 3:
                    break
            else:
                stable_for = 0
                last = current
            time.sleep(0.2)

    def _log_navigation(self, frame) -> None:
        try:
            main_frame = getattr(self.page, "main_frame", None)
            is_main = (
                frame == main_frame
                if main_frame is not None
                else getattr(frame, "parent_frame", None) is None
            )
            # Подфреймы (iframe) не должны перезаписывать URL основной страницы.
            if not is_main:
                return
            url = frame.url
        except Exception:
            return
        if not url or url == self._last_url:
            return
        self._last_url = url
        logger.info("Browser URL changed: %s", url)

    def look_around(self) -> None:
        """Move and scroll like a person reading the form before submitting."""
        if self.page is None:
            return
        try:
            box = self.viewport or {"width": 1366, "height": 768}
            width = int(box.get("width") or 1366)
            height = int(box.get("height") or 768)
            human_pause(1.2, 2.8)
            for _ in range(random.randint(3, 6)):
                x = random.randint(80, max(120, width - 80))
                y = random.randint(80, max(120, height - 80))
                self.page.mouse.move(x, y, steps=random.randint(8, 18))
                time.sleep(random.uniform(0.15, 0.45))
            self.page.mouse.wheel(0, random.randint(120, 360))
            human_pause(0.6, 1.4)
            self.page.mouse.wheel(0, -random.randint(40, 160))
            human_pause(0.8, 2.0)
            logger.info("Human-like pause finished before submit")
        except Exception as exc:
            logger.debug("look_around skipped: %s", exc)

    def goto(self, url: str, timeout_ms: int = 90000) -> str:
        """Open ``url`` in the open page, like a click in the email.

        Returns the page URL after the navigation. The cookies are refreshed,
        because SheerID may set new ones on the way.
        """
        if self.page is None:
            raise BrowserUnavailable("Browser page is not open")
        logger.info("Browser opens %s", url)
        human_pause(1.5, 3.5)
        self.page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            self.page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:  # a page that keeps a connection open must not stop us
            pass
        if self._context is not None:
            try:
                self.cookies = self._context.cookies()
            except Exception:
                pass
        logger.info("Browser URL after opening the link: %s", self.page.url)
        return self.page.url

    def _refresh_cookies(self) -> None:
        if self._context is None:
            return
        try:
            self.cookies = self._context.cookies()
        except Exception:
            pass

    def ensure_origin(
        self,
        target_url: str,
        fallback_url: Optional[str] = None,
        timeout_ms: int = 90000,
    ) -> bool:
        """Убедиться, что открытая страница находится на том же origin, что и target_url."""
        if self.page is None:
            return False
        target_origin = _url_origin(target_url)
        if not target_origin:
            return True
        current_url = getattr(self.page, "url", "") or ""
        if _url_origin(current_url) == target_origin:
            return True

        # Выбираем безопасный URL на целевом origin, чтобы не попасть на корень с редиректом на логин.
        if fallback_url and _url_origin(fallback_url) == target_origin:
            return_url = fallback_url
        elif self.url and _url_origin(self.url) == target_origin:
            return_url = self.url
        elif self.verification_id and self.verification_id != "pending":
            return_url = f"{target_origin}/verify/?verificationId={self.verification_id}"
        else:
            return_url = f"{target_origin}/"

        logger.warning(
            "Страница браузера оказалась на другом домене (%s); возврат на %s для origin %s",
            current_url or "empty",
            return_url,
            target_origin,
        )
        try:
            self.page.goto(
                return_url, wait_until="domcontentloaded", timeout=timeout_ms
            )
        except Exception as exc:
            if "ERR_HTTP_RESPONSE_CODE_FAILURE" not in str(exc):
                logger.warning(
                    "Не удалось вернуть страницу на %s: %s", return_url, exc
                )
                return False
            try:
                self.page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass
        self._wait_for_url_stable(timeout_ms=5000)
        self._refresh_cookies()
        after_url = getattr(self.page, "url", "") or ""
        self._last_url = after_url
        if _url_origin(after_url) != target_origin:
            logger.warning(
                "После возврата на %s страница снова оказалась на чужом домене (%s)",
                return_url,
                after_url or "empty",
            )
            return False
        logger.info("Страница браузера возвращена на целевой origin: %s", after_url)
        return True

    def warm_up(self) -> None:
        """Прогреть текущую страницу верификации без ухода на корневой домен."""
        if self.page is None:
            return
        # Нельзя переходить на голый https://services.sheerid.com — он редиректит
        # на https://my.sheerid.com/ -> https://auth.sheerid.com/u/login/identifier.
        if not self.ensure_origin(self.url, fallback_url=self.url, timeout_ms=60000):
            logger.warning("Прогрев пропущен: страница не на домене %s", self.url)
            return
        try:
            for selector in ("button:has-text('Accept')", "button:has-text('Accept all')", "#onetrust-accept-btn-handler"):
                loc = self.page.locator(selector)
                if loc.count() > 0:
                    loc.first.click(timeout=2000)
                    break
        except Exception:
            pass
        try:
            self.page.mouse.wheel(0, random.randint(200, 600))
            time.sleep(random.uniform(0.2, 0.6))
            self.page.mouse.wheel(0, -random.randint(100, 300))
        except Exception:
            pass
        time.sleep(random.uniform(4.0, 8.0))
        # Если скрипт или клик на странице увёл её на другой домен, возвращаем обратно.
        self.ensure_origin(self.url, fallback_url=self.url, timeout_ms=60000)
        self._refresh_cookies()

    def inject_captcha_token(self, token: str) -> None:
        """Write the solved Turnstile token into the page field.

        Waits for the widget to exist before injecting, then waits for an
        acceptance signal (widget disappears or state changes) afterwards.
        """
        if not token or self.page is None:
            return
        # Wait for the widget element to exist.
        try:
            self.page.wait_for_selector(
                "input[name='cf-turnstile-response'], textarea[name='cf-turnstile-response'], .cf-turnstile",
                timeout=10000,
            )
        except Exception:
            pass
        # Initial delay 2-4s before injecting.
        time.sleep(random.uniform(2.0, 4.0))
        script = """
        (token) => {
          const names = [
            'cf-turnstile-response',
            'captchaToken',
            'captcha-token',
            'turnstileToken'
          ];
          let written = 0;
          for (const name of names) {
            const nodes = document.querySelectorAll(
              `input[name="${name}"], textarea[name="${name}"], #${name}`
            );
            for (const node of nodes) {
              node.value = token;
              node.dispatchEvent(new Event('input', { bubbles: true }));
              node.dispatchEvent(new Event('change', { bubbles: true }));
              written += 1;
            }
          }
          return written;
        }
        """
        try:
            written = self.page.evaluate(script, token)
            logger.info(
                "Turnstile token written into the page (%d field(s))", written
            )
        except Exception as exc:
            logger.warning("Could not write the Turnstile token into the page: %s", exc)
        # Wait for acceptance signal: widget disappears or state changes.
        try:
            self.page.wait_for_function(
                "() => !document.querySelector('.cf-turnstile') || document.querySelector('input[name=\"cf-turnstile-response\"]')?.value",
                timeout=5000,
            )
        except Exception:
            pass

    def read_identity(self) -> Dict[str, object]:
        """Read the full identity the browser reports for this context."""
        script = """
        () => {
          const d = navigator.userAgentData || {};
          const brands = (d.brands || [])
            .map((b) => `"${b.brand}";v="${b.version}"`)
            .join(', ');
          return {
            ua: navigator.userAgent,
            language: navigator.language || 'en-US',
            languages: (navigator.languages || []).join(',') || 'en-US',
            brands: brands,
            mobile: d.mobile ? '?1' : '?0',
            platform: d.platform || ''
          };
        }
        """
        info = self.page.evaluate(script) if self.page is not None else {}
        wire = getattr(self, "_wire_headers", None) or {}
        user_agent = wire.get("user-agent") or info.get("ua") or self.user_agent
        language = wire.get("accept-language") or info.get("languages") or info.get("language") or "en-US"
        brands = wire.get("sec-ch-ua") or info.get("brands") or ""
        brands_empty = not brands
        if brands_empty:
            logger.warning("brands empty in page; UA hint applied")
            # Build a hint from the real UA version instead of a hardcoded one.
            m = re.search(r"Chrome/(\d+)", user_agent or "")
            ver = m.group(1) if m else "136"
            brands = (
                f'"Not.A/Brand";v="99", "Chromium";v="{ver}", '
                f'"Google Chrome";v="{ver}"'
            )
        wire_platform = (wire.get("sec-ch-ua-platform") or "").strip().strip('"')
        platform = wire_platform or (info.get("platform") or "").strip()
        # Приоритет: реальный заголовок sec-ch-ua-platform от Chromium -> navigator.userAgentData -> UA.
        if platform:
            platform_str = platform
        elif "Mac" in (user_agent or ""):
            platform_str = "macOS"
        elif "Linux" in (user_agent or ""):
            platform_str = "Linux"
        else:
            platform_str = "Windows"
        return {
            "user_agent": user_agent,
            "accept_language": language,
            "sec_ch_ua": brands,
            "sec_ch_ua_platform": f'"{platform_str}"',
            "brands_empty": brands_empty,
        }

    def _browser_headers(self, target_url: Optional[str] = None) -> Dict[str, str]:
        """Сформировать заголовки браузера с корректными origin и referer для target_url."""
        identity = self.read_identity()
        target_origin = _url_origin(target_url) or _url_origin(self.url) or "https://services.sheerid.com"
        page_url = self.page.url if self.page is not None else ""
        if page_url and _url_origin(page_url) == target_origin:
            referer = page_url
        elif self.url and _url_origin(self.url) == target_origin:
            referer = self.url
        else:
            referer = f"{target_origin}/"
        headers = {
            "content-type": "application/json",
            "accept": "application/json, text/plain, */*",
            "accept-language": identity["accept_language"],
            "user-agent": identity["user_agent"],
            "origin": target_origin,
            "referer": referer,
            "sec-ch-ua": identity["sec_ch_ua"],
            "sec-ch-ua-platform": identity["sec_ch_ua_platform"],
            "sec-ch-ua-mobile": "?0",
        }
        return headers

    FETCH_SCRIPT = """
    async ({url, payload, timeoutMs}) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      try {
        const response = await fetch(url, {
          method: 'POST',
          credentials: 'include',
          headers: {'content-type': 'application/json'},
          body: payload,
          signal: controller.signal
        });
        const text = await response.text();
        return {status: response.status, text: text, url: response.url};
      } finally {
        clearTimeout(timer);
      }
    }
    """

    def _fetch_in_page(
        self, url: str, payload: str, timeout_ms: int
    ) -> Tuple[int, str]:
        """Run the POST as a page fetch, so Chromium makes the headers."""
        result = self.page.evaluate(
            self.FETCH_SCRIPT,
            {"url": url, "payload": payload, "timeoutMs": timeout_ms},
        )
        return int(result.get("status") or 0), result.get("text") or ""

    # Временные коды обрыва прокси/шлюза, при которых имеет смысл повторить запрос.
    TRANSIENT_PROXY_STATUSES = frozenset({502, 503, 504, 520, 521, 522, 523, 524})

    def post_json(
        self,
        url: str,
        body: Optional[Dict],
        timeout_ms: int = 90000,
        max_in_page_attempts: int = 2,
    ) -> Tuple[object, int]:
        """POST JSON from inside the open page and return (data, status).

        The POST runs as a page ``fetch`` first, so Chromium writes the
        cookies and the client hints itself and ``page.on('request')`` can
        report them. Transient proxy drops (``Failed to fetch`` / 502 / 522)
        are retried before falling back to ``page.request.post``.
        The page stays open.
        """
        if self.page is None:
            raise BrowserUnavailable("Browser page is not open")
        payload = json.dumps(body if isinstance(body, dict) else {})
        on_target_origin = self.ensure_origin(url, timeout_ms=timeout_ms)
        before = self.page.url
        target = url.split("?")[0]
        target_origin = _url_origin(url)
        sent: Dict[str, str] = {}
        used_fallback = False

        def remember(request) -> None:
            try:
                method = (getattr(request, "method", "POST") or "POST").upper()
                if method == "POST" and request.url.split("?")[0] == target:
                    try:
                        headers = request.all_headers()
                    except Exception:
                        headers = request.headers
                    sent.clear()
                    sent.update(headers)
            except Exception:
                return

        def _fallback_post() -> Tuple[int, str]:
            last_status = 0
            last_text = ""
            for fb_attempt in range(2):
                if fb_attempt > 0:
                    logger.warning(
                        "Fallback page.request вернул HTTP %s; повтор через 2с",
                        last_status,
                    )
                    time.sleep(2.0)
                response = self.page.request.post(
                    url,
                    data=payload,
                    headers=self._browser_headers(url),
                    timeout=timeout_ms,
                )
                last_status = int(response.status)
                last_text = response.text()
                if last_status not in self.TRANSIENT_PROXY_STATUSES:
                    return last_status, last_text
            return last_status, last_text

        self.page.on("request", remember)
        try:
            if on_target_origin:
                status = 0
                text = ""
                last_exc: Optional[Exception] = None
                attempts = max(1, int(max_in_page_attempts))
                for attempt in range(attempts):
                    if attempt > 0:
                        sent.clear()
                        time.sleep(2.5)
                        if not self.ensure_origin(url, timeout_ms=timeout_ms):
                            break
                    try:
                        status, text = self._fetch_in_page(url, payload, timeout_ms)
                        last_exc = None
                        if (
                            status in self.TRANSIENT_PROXY_STATUSES
                            and attempt + 1 < attempts
                        ):
                            logger.warning(
                                "In-page POST вернул HTTP %s (попытка %d/%d); повтор",
                                status,
                                attempt + 1,
                                attempts,
                            )
                            continue
                        break
                    except Exception as exc:
                        last_exc = exc
                        sent.clear()
                        still_same_origin = (
                            not target_origin
                            or _url_origin(getattr(self.page, "url", "")) == target_origin
                        )
                        if still_same_origin and attempt + 1 < attempts:
                            logger.warning(
                                "In-page POST завершился ошибкой (%s, попытка %d/%d) на %s; повтор через 2.5с",
                                exc,
                                attempt + 1,
                                attempts,
                                self.page.url,
                            )
                            continue
                        break
                if last_exc is not None:
                    sent.clear()
                    used_fallback = True
                    logger.warning(
                        "In-page POST завершился ошибкой (%s) на странице %s; откат на page.request",
                        last_exc,
                        self.page.url,
                    )
                    status, text = _fallback_post()
            else:
                used_fallback = True
                logger.warning(
                    "In-page POST пропущен: страница находится на чужом домене (%s); отправка через page.request",
                    self.page.url,
                )
                status, text = _fallback_post()
        finally:
            try:
                self.page.remove_listener("request", remember)
            except Exception:
                pass
        after = self.page.url
        if after != before:
            logger.info("Browser URL changed after POST: %s -> %s", before, after)
        try:
            data = json.loads(text) if text else {}
        except Exception:
            data = text
        if used_fallback:
            context_cookies = 0
            if self._context is not None:
                try:
                    context_cookies = len(self._context.cookies([url]))
                except Exception:
                    try:
                        context_cookies = len(self._context.cookies())
                    except Exception:
                        context_cookies = 0
            logger.info(
                "Browser POST %s отправлен через fallback page.request (context_cookies=%d)",
                url.rsplit("/", 1)[-1],
                context_cookies,
            )
        elif sent:
            logger.info(
                "Browser POST %s sent: sec-ch-ua=%s sec-ch-ua-platform=%s "
                "user-agent=%s cookie=%s",
                url.rsplit("/", 1)[-1],
                sent.get("sec-ch-ua"),
                sent.get("sec-ch-ua-platform"),
                sent.get("user-agent"),
                "present" if sent.get("cookie") else "missing",
            )
        else:
            logger.warning(
                "Browser POST %s: the request event did not report headers",
                url.rsplit("/", 1)[-1],
            )
        logger.info(
            "Browser POST %s -> HTTP %s (currentStep=%s, errorIds=%s)",
            url.rsplit("/", 1)[-1],
            status,
            data.get("currentStep") if isinstance(data, dict) else "?",
            ",".join(self._error_ids(data)) or "none",
        )
        return data, status

    @staticmethod
    def _error_ids(data: object) -> list:
        if not isinstance(data, dict):
            return []
        value = data.get("errorIds") or []
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value if item]

    def extract_verification_id(self) -> Optional[str]:
        """Extract verificationId from the open page."""
        if self.page is None:
            return None
        # from URL
        try:
            from utils.sheerid_base import BaseSheerIDVerifier
            vid = BaseSheerIDVerifier.parse_verification_id(self.page.url)
            if vid:
                return vid
        except Exception:
            pass
        # __NEXT_DATA__
        try:
            data = self.page.evaluate("() => window.__NEXT_DATA__")
            vid = self._find_verification_id(data)
            if vid:
                return vid
        except Exception:
            pass
        # window.__INITIAL_STATE__
        try:
            data = self.page.evaluate("() => window.__INITIAL_STATE__")
            vid = self._find_verification_id(data)
            if vid:
                return vid
        except Exception:
            pass
        return None

    @staticmethod
    def _find_verification_id(obj) -> Optional[str]:
        import re

        if isinstance(obj, str):
            m = re.search(r"verificationId=([a-f0-9]+)", obj, re.IGNORECASE)
            if m:
                return m.group(1)
            if re.fullmatch(r"[a-f0-9]{20,}", obj):
                return obj
            return None
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(k, str) and "verificationid" in k.lower():
                    if isinstance(v, str) and re.fullmatch(r"[a-f0-9]{20,}", v):
                        return v
                found = SheerIDBrowser._find_verification_id(v)
                if found:
                    return found
        if isinstance(obj, list):
            for item in obj:
                found = SheerIDBrowser._find_verification_id(item)
                if found:
                    return found
        return None

    def close(self) -> None:
        """Close page, context, browser and Playwright, in that order."""
        page = self.page
        context = self._context
        browser = self._browser
        playwright = self._pw
        for item in (page, context, browser):
            try:
                if item is not None:
                    item.close()
            except Exception:
                pass
        try:
            if playwright is not None:
                playwright.stop()
        except Exception:
            pass
        self.page = None
        self._context = None
        self._browser = None
        self._pw = None
        logger.info("Browser context closed: verificationId=%s", self.verification_id)