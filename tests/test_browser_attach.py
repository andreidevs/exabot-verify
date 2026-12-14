import unittest

from utils.sheerid_base import BaseSheerIDVerifier, _platform_from_ua

LINUX_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)
WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)
FIXED_PROXY = "http://user-old@gate.decodo.com:7000"


class TestPlatformFromUA(unittest.TestCase):
    def test_linux(self):
        self.assertEqual(_platform_from_ua(LINUX_UA), "Linux")

    def test_windows(self):
        self.assertEqual(_platform_from_ua(WINDOWS_UA), "Windows")

    def test_android_before_linux(self):
        ua = (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/159.0.0.0 Mobile Safari/537.36"
        )
        self.assertEqual(_platform_from_ua(ua), "Android")

    def test_macos(self):
        ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
        )
        self.assertEqual(_platform_from_ua(ua), "macOS")

    def test_empty_defaults_to_windows(self):
        self.assertEqual(_platform_from_ua(""), "Windows")


class _FakeBrowser:
    def __init__(self, proxy=""):
        self.proxy = proxy

    def read_identity(self):
        return {
            "user_agent": LINUX_UA,
            "accept_language": "en-US,en;q=0.9",
            "sec_ch_ua": '"Not.A/Brand";v="99", "Chromium";v="159", "Google Chrome";v="159"',
            "sec_ch_ua_platform": '"Linux"',
        }


class TestAttachBrowser(unittest.TestCase):
    def test_attach_adopts_identity(self):
        verifier = BaseSheerIDVerifier(verification_id="testvid0001")
        browser = _FakeBrowser()
        verifier.attach_browser(browser)
        self.assertIs(verifier._browser, browser)
        self.assertEqual(verifier._browser_ua, LINUX_UA)
        self.assertEqual(verifier._attempt_start_ua, LINUX_UA)
        self.assertEqual(verifier.profile.user_agent, LINUX_UA)
        self.assertEqual(verifier.profile.sec_ch_ua_platform, '"Linux"')

    def test_attach_adopts_browser_proxy(self):
        browser_proxy = (
            "http://user-test-country-us-session-abc123def456"
            "-sessionduration-30@gate.decodo.com:7000"
        )
        verifier = BaseSheerIDVerifier(
            verification_id="testvid0002", proxy=FIXED_PROXY
        )
        verifier.attach_browser(_FakeBrowser(proxy=browser_proxy))
        self.assertEqual(verifier.proxy, browser_proxy)
        self.assertEqual(verifier.session_id, "abc123def456")
        self.assertEqual(verifier._http_client_proxy, browser_proxy)

    def test_detach_keeps_browser_open(self):
        verifier = BaseSheerIDVerifier(verification_id="testvid0003")
        verifier.attach_browser(_FakeBrowser())
        verifier.detach_browser()
        self.assertIsNone(verifier._browser)

    def test_new_attempt_derives_platform_from_browser_ua(self):
        verifier = BaseSheerIDVerifier(
            verification_id="testvid0004", proxy=FIXED_PROXY
        )
        verifier._browser_ua = LINUX_UA
        verifier._new_attempt(force=True)
        self.assertEqual(verifier.profile.user_agent, LINUX_UA)
        self.assertEqual(verifier.profile.sec_ch_ua_platform, "Linux")

    def test_new_attempt_falls_back_to_windows_without_browser(self):
        verifier = BaseSheerIDVerifier(
            verification_id="testvid0005", proxy=FIXED_PROXY
        )
        verifier._new_attempt(force=True)
        self.assertEqual(verifier.profile.sec_ch_ua_platform, "Windows")


if __name__ == "__main__":
    unittest.main()