"""Live check: print the real headers Chromium sends for a page request.

Set SHEERID_LIVE_TEST=1 to run it. SHEERID_TEST_ID sets the verification id.
"""
import os
import unittest
from unittest.mock import patch

from utils import sheerid_browser


class BrowserHeaderTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("SHEERID_LIVE_TEST") == "1", "set SHEERID_LIVE_TEST=1"
    )
    def test_page_request_sends_matching_client_hints(self):
        verification_id = os.getenv("SHEERID_TEST_ID", "test")
        offer_url = (
            "https://services.sheerid.com/verify/"
            f"?verificationId={verification_id}"
        )
        api_url = f"https://services.sheerid.com/rest/v2/verification/{verification_id}"
        browser = sheerid_browser.open_ctx(
            verification_id, offer_url, headless=True
        )
        sent = {}

        def remember(request):
            if request.url.split("?")[0] == api_url:
                sent.clear()
                sent.update(request.headers)

        try:
            browser.open()
            # Register before the send, so the request is captured.
            browser.page.on("request", remember)
            headers = browser._browser_headers()
            # Run the GET inside the page: Chromium makes the request, so the
            # cookies and client hints are the real ones, and page.on sees it.
            result = browser.page.evaluate(
                """
                async (url) => {
                  const response = await fetch(url, {
                    method: 'GET',
                    credentials: 'include',
                    headers: {'accept': 'application/json, text/plain, */*'}
                  });
                  return {status: response.status};
                }
                """,
                api_url,
            )
            self.assertTrue(sent, "page.on('request') did not report the GET")
            print(
                "status=%s sec-ch-ua=%s sec-ch-ua-platform=%s user-agent=%s "
                "cookie=%s"
                % (
                    result.get("status"),
                    sent.get("sec-ch-ua"),
                    sent.get("sec-ch-ua-platform"),
                    sent.get("user-agent"),
                    sent.get("cookie"),
                )
            )
            platform = (sent.get("sec-ch-ua-platform") or "").strip('"')
            self.assertEqual(
                platform,
                "Windows",
                f"sec-ch-ua-platform is not Windows: {sent.get('sec-ch-ua-platform')!r}",
            )
            self.assertIn(
                "Google Chrome",
                sent.get("sec-ch-ua") or "",
                f"sec-ch-ua has no Google Chrome: {sent.get('sec-ch-ua')!r}",
            )
            self.assertEqual(sent.get("user-agent"), headers["user-agent"])
        finally:
            browser.close()


class BrowserProxyTests(unittest.TestCase):
    """The browser must use the same exit IP as the HTTP client."""

    def test_empty_proxy_means_direct(self):
        self.assertIsNone(sheerid_browser.playwright_proxy(""))
        self.assertIsNone(sheerid_browser.playwright_proxy("   "))

    def test_proxy_with_credentials_is_split(self):
        config = sheerid_browser.playwright_proxy("http://bob:s3cret@1.2.3.4:8000")

        self.assertEqual(config["server"], "http://1.2.3.4:8000")
        self.assertEqual(config["username"], "bob")
        self.assertEqual(config["password"], "s3cret")

    def test_encoded_password_is_decoded_for_the_browser(self):
        config = sheerid_browser.playwright_proxy(
            "http://bob:p%40ss%3Aword@1.2.3.4:8000"
        )

        self.assertEqual(config["server"], "http://1.2.3.4:8000")
        self.assertEqual(config["username"], "bob")
        self.assertEqual(config["password"], "p@ss:word")

    def test_proxy_without_credentials_is_kept(self):
        config = sheerid_browser.playwright_proxy("socks5://1.2.3.4:1080")

        self.assertEqual(config, {"server": "socks5://1.2.3.4:1080"})

    def test_open_ctx_hands_the_proxy_to_the_session(self):
        browser = sheerid_browser.open_ctx(
            "abc", "https://services.sheerid.com/verify/?verificationId=abc",
            proxy="http://1.2.3.4:8000",
        )

        self.assertEqual(browser.proxy, "http://1.2.3.4:8000")


class _FakeLocator:
    def count(self):
        return 0


class _FakeMouse:
    def __init__(self):
        self.wheels = []

    def wheel(self, x, y):
        self.wheels.append((x, y))


class _FakeRequestResponse:
    def __init__(self, status=200, text='{"currentStep":"docUpload"}'):
        self.status = status
        self._text = text

    def text(self):
        return self._text


class _FakePageRequest:
    def __init__(self, response=None):
        self.calls = []
        self.response = response or _FakeRequestResponse()

    def post(self, url, data=None, headers=None, timeout=None):
        self.calls.append(
            {"url": url, "data": data, "headers": dict(headers or {}), "timeout": timeout}
        )
        return self.response


class _FakeEventRequest:
    def __init__(self, url, method="POST", headers=None):
        self.url = url
        self.method = method
        self.headers = dict(headers or {})

    def all_headers(self):
        return dict(self.headers)


class _FakeContext:
    def __init__(self, cookies=None):
        self._cookies = list(cookies or [])

    def cookies(self, urls=None):
        return list(self._cookies)


class _FakePage:
    def __init__(self, url, goto_handler=None, evaluate_handler=None, request_response=None):
        self.url = url
        self.goto_calls = []
        self._goto_handler = goto_handler
        self._evaluate_handler = evaluate_handler
        self.listeners = {}
        self.mouse = _FakeMouse()
        self.request = _FakePageRequest(response=request_response)

    def goto(self, url, wait_until=None, timeout=None):
        self.goto_calls.append(url)
        if self._goto_handler is not None:
            self.url = self._goto_handler(url)
        else:
            self.url = url
        return None

    def locator(self, selector):
        return _FakeLocator()

    def on(self, event, callback):
        self.listeners.setdefault(event, []).append(callback)

    def remove_listener(self, event, callback):
        if event in self.listeners and callback in self.listeners[event]:
            self.listeners[event].remove(callback)

    def emit(self, event, payload):
        for cb in list(self.listeners.get(event, [])):
            cb(payload)

    def evaluate(self, script, arg=None):
        if self._evaluate_handler is not None:
            return self._evaluate_handler(script, arg)
        return {
            "ua": "Mozilla/5.0 Chrome/136.0.0.0",
            "language": "en-US",
            "languages": "en-US,en",
            "brands": '"Google Chrome";v="136"',
            "mobile": "?0",
            "platform": "Windows",
        }


class BrowserOriginGuardTests(unittest.TestCase):
    """Защита от увода страницы на auth.sheerid.com при прогреве и in-page POST."""

    OFFER_URL = "https://services.sheerid.com/verify/prog123/?verificationId=abc123"
    API_URL = (
        "https://services.sheerid.com/rest/v2/verification/abc123/"
        "step/collectStudentPersonalInfo"
    )
    LOGIN_URL = "https://auth.sheerid.com/u/login/identifier?state=xyz"

    def test_warm_up_stays_on_verify_url_and_does_not_open_root(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser.page = _FakePage(self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])

        with patch("utils.sheerid_browser.time.sleep"):
            browser.warm_up()

        # Не должно быть перехода на корневой https://services.sheerid.com (редирект на логин).
        self.assertEqual(browser.page.goto_calls, [])
        self.assertEqual(browser.page.url, self.OFFER_URL)
        self.assertEqual(len(browser.cookies), 1)

    def test_warm_up_recovers_if_page_drifted_to_auth_domain(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser.page = _FakePage(self.LOGIN_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])

        with patch("utils.sheerid_browser.time.sleep"):
            browser.warm_up()

        self.assertEqual(browser.page.goto_calls, [self.OFFER_URL])
        self.assertEqual(browser.page.url, self.OFFER_URL)

    def test_post_json_recovers_from_auth_redirect_before_in_page_fetch(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])

        def eval_handler(script, arg):
            if isinstance(arg, dict) and arg.get("url") == self.API_URL:
                # Проверяем, что fetch выполняется уже на правильном домене.
                self.assertEqual(browser.page.url, self.OFFER_URL)
                browser.page.emit(
                    "request",
                    _FakeEventRequest(
                        self.API_URL,
                        method="POST",
                        headers={
                            "cookie": "sid=1",
                            "user-agent": "Chrome/136",
                            "sec-ch-ua": '"Google Chrome";v="136"',
                            "sec-ch-ua-platform": '"Windows"',
                        },
                    ),
                )
                return {"status": 200, "text": '{"currentStep":"docUpload"}'}
            return {}

        browser.page = _FakePage(self.LOGIN_URL, evaluate_handler=eval_handler)

        with patch("utils.sheerid_browser.time.sleep"):
            data, status = browser.post_json(self.API_URL, {"firstName": "Ada"})

        self.assertEqual(status, 200)
        self.assertEqual(data, {"currentStep": "docUpload"})
        self.assertEqual(browser.page.goto_calls, [self.OFFER_URL])
        self.assertEqual(browser.page.request.calls, [])

    def test_post_json_skips_in_page_fetch_when_redirect_cannot_be_escaped(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])
        fetch_called = []

        def eval_handler(script, arg):
            if isinstance(arg, dict) and "url" in arg:
                fetch_called.append(arg["url"])
                raise RuntimeError("TypeError: Failed to fetch")
            return {
                "ua": "Mozilla/5.0 Chrome/136.0.0.0",
                "language": "en-US",
                "languages": "en-US,en",
                "brands": '"Google Chrome";v="136"',
                "mobile": "?0",
                "platform": "Windows",
            }

        browser.page = _FakePage(
            self.LOGIN_URL,
            goto_handler=lambda _url: self.LOGIN_URL,
            evaluate_handler=eval_handler,
        )

        with patch("utils.sheerid_browser.time.sleep"):
            data, status = browser.post_json(self.API_URL, {"firstName": "Ada"})

        self.assertEqual(status, 200)
        self.assertEqual(data, {"currentStep": "docUpload"})
        self.assertEqual(fetch_called, [])
        self.assertEqual(len(browser.page.request.calls), 1)
        sent_headers = browser.page.request.calls[0]["headers"]
        self.assertEqual(sent_headers["origin"], "https://services.sheerid.com")
        self.assertEqual(sent_headers["referer"], self.OFFER_URL)

    def test_post_json_fallback_uses_safe_referer_and_ignores_options(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])

        def eval_handler(script, arg):
            if isinstance(arg, dict) and arg.get("url") == self.API_URL:
                # Имитируем CORS preflight OPTIONS без cookie и падение fetch с уводом на логин.
                browser.page.emit(
                    "request",
                    _FakeEventRequest(self.API_URL, method="OPTIONS", headers={}),
                )
                browser.page.url = self.LOGIN_URL
                raise RuntimeError("TypeError: Failed to fetch")
            return {
                "ua": "Mozilla/5.0 Chrome/136.0.0.0",
                "language": "en-US",
                "languages": "en-US,en",
                "brands": '"Google Chrome";v="136"',
                "mobile": "?0",
                "platform": "Windows",
            }

        browser.page = _FakePage(self.OFFER_URL, evaluate_handler=eval_handler)

        with patch("utils.sheerid_browser.time.sleep"):
            data, status = browser.post_json(self.API_URL, {"firstName": "Ada"})

        self.assertEqual(status, 200)
        self.assertEqual(data, {"currentStep": "docUpload"})
        self.assertEqual(len(browser.page.request.calls), 1)
        sent_headers = browser.page.request.calls[0]["headers"]
        self.assertEqual(sent_headers["referer"], self.OFFER_URL)
        self.assertEqual(sent_headers["origin"], "https://services.sheerid.com")

    def test_log_navigation_ignores_subframe_urls(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        main_frame = type("Frame", (), {"url": self.OFFER_URL, "parent_frame": None})()
        sub_frame = type(
            "Frame",
            (),
            {"url": "https://challenges.cloudflare.com/cdn-cgi/frame", "parent_frame": main_frame},
        )()
        page = _FakePage(self.OFFER_URL)
        page.main_frame = main_frame
        browser.page = page
        browser._last_url = self.OFFER_URL

        browser._log_navigation(sub_frame)
        self.assertEqual(browser._last_url, self.OFFER_URL)

        main_frame.url = self.LOGIN_URL
        browser._log_navigation(main_frame)
        self.assertEqual(browser._last_url, self.LOGIN_URL)

    def test_read_identity_prefers_user_agent_data_platform(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser.page = _FakePage(
            self.OFFER_URL,
            evaluate_handler=lambda _s, _a: {
                "ua": "Mozilla/5.0 (X11; Linux x86_64) Chrome/136.0.0.0",
                "language": "en-US",
                "languages": "en-US,en",
                "brands": '"Google Chrome";v="136"',
                "mobile": "?0",
                "platform": "Windows",
            },
        )
        identity = browser.read_identity()
        self.assertEqual(identity["sec_ch_ua_platform"], '"Windows"')

        browser.page = _FakePage(
            self.OFFER_URL,
            evaluate_handler=lambda _s, _a: {
                "ua": "Mozilla/5.0 (X11; Linux x86_64) Chrome/136.0.0.0",
                "language": "en-US",
                "languages": "en-US,en",
                "brands": '"Google Chrome";v="136"',
                "mobile": "?0",
                "platform": "",
            },
        )
        identity_fallback = browser.read_identity()
        self.assertEqual(identity_fallback["sec_ch_ua_platform"], '"Linux"')

    def test_read_identity_prefers_captured_wire_headers(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._wire_headers = {
            "user-agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/136.0.7103.25",
            "sec-ch-ua": '"Not.A/Brand";v="99", "Chromium";v="136"',
            "sec-ch-ua-platform": '"Linux"',
            "accept-language": "en-US,en;q=0.9",
        }
        browser.page = _FakePage(
            self.OFFER_URL,
            evaluate_handler=lambda _s, _a: {
                "ua": "Mozilla/5.0 (Windows NT 10.0) Chrome/136.0.0.0",
                "language": "en-US",
                "languages": "en-US",
                "brands": '"Google Chrome";v="136"',
                "mobile": "?0",
                "platform": "Windows",
            },
        )

        identity = browser.read_identity()
        self.assertEqual(
            identity["user_agent"],
            "Mozilla/5.0 (X11; Linux x86_64) Chrome/136.0.7103.25",
        )
        self.assertEqual(
            identity["sec_ch_ua"],
            '"Not.A/Brand";v="99", "Chromium";v="136"',
        )
        self.assertEqual(identity["sec_ch_ua_platform"], '"Linux"')

    def test_privacy_filter_keeps_chrome_version_and_masks_ip_and_email_token(self):
        import logging

        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="ua=Chrome/136.0.7103.25 ip=203.0.113.5 link=https://x/?emailToken=248144&id=6b1c4f35b5c43a7ead99fb22",
            args=(),
            exc_info=None,
        )
        sheerid_browser._PrivacyFilter().filter(record)
        self.assertIn("Chrome/136.0.7103.25", record.msg)
        self.assertIn("ip=***.***.***.***", record.msg)
        self.assertIn("emailToken=******", record.msg)
        self.assertNotIn("248144", record.msg)
        self.assertNotIn("6b1c4f35b5c43a7ead99fb22", record.msg)

    def test_timezone_for_region_preserves_us_iana_timezones(self):
        self.assertEqual(
            sheerid_browser.timezone_for_region("America/Phoenix"), "America/Phoenix"
        )
        self.assertEqual(
            sheerid_browser.timezone_for_region("phoenix"), "America/Phoenix"
        )
        self.assertEqual(
            sheerid_browser.timezone_for_region("America/Denver"), "America/Denver"
        )
        self.assertEqual(
            sheerid_browser.timezone_for_region("America/Detroit"), "America/Detroit"
        )
        self.assertEqual(
            sheerid_browser.timezone_for_region("Pacific/Honolulu"), "Pacific/Honolulu"
        )

    def test_post_json_retries_transient_failed_to_fetch_on_same_origin(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])
        attempts = {"count": 0}

        def eval_handler(script, arg):
            if isinstance(arg, dict) and arg.get("url") == self.API_URL:
                attempts["count"] += 1
                if attempts["count"] == 1:
                    raise RuntimeError("TypeError: Failed to fetch")
                return {"status": 200, "text": '{"currentStep":"emailLoop"}'}
            return {}

        browser.page = _FakePage(self.OFFER_URL, evaluate_handler=eval_handler)

        with patch("utils.sheerid_browser.time.sleep"):
            data, status = browser.post_json(self.API_URL, {"firstName": "Ada"})

        self.assertEqual(status, 200)
        self.assertEqual(data, {"currentStep": "emailLoop"})
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(browser.page.request.calls, [])

    def test_post_json_retries_transient_522_status(self):
        browser = sheerid_browser.SheerIDBrowser("abc123", self.OFFER_URL)
        browser._context = _FakeContext([{"name": "sid", "value": "1"}])
        responses = [
            {"status": 522, "text": "Proxy timeout"},
            {"status": 200, "text": '{"currentStep":"emailLoop"}'},
        ]

        def eval_handler(script, arg):
            if isinstance(arg, dict) and arg.get("url") == self.API_URL:
                return responses.pop(0)
            return {}

        browser.page = _FakePage(self.OFFER_URL, evaluate_handler=eval_handler)

        with patch("utils.sheerid_browser.time.sleep"):
            data, status = browser.post_json(self.API_URL, {"firstName": "Ada"})

        self.assertEqual(status, 200)
        self.assertEqual(data, {"currentStep": "emailLoop"})
        self.assertEqual(responses, [])


if __name__ == "__main__":
    unittest.main()
