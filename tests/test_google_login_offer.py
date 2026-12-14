"""Regression tests for the student-offer fallback in utils.google_login."""
import unittest
from unittest import mock

from utils.google_login import (
    OfferNotAvailableError,
    _offer_unavailable,
    capture_offer_url,
)


class FakePage:
    """Minimal stand-in for a Playwright page used by capture_offer_url."""

    def __init__(self, body_text="", url="https://one.google.com/ai-student"):
        self._body_text = body_text
        self.url = url
        self.goto_calls = []

    def goto(self, url, **kwargs):
        self.goto_calls.append(url)

    def evaluate(self, script):
        return self._body_text

    def wait_for_timeout(self, ms):
        return None

    def locator(self, selector):
        return FakeLocator()


class FakeLocator:
    first = None

    def __init__(self):
        self.first = self

    def is_visible(self, timeout=None):
        return False

    def click(self):
        return None

    def get_attribute(self, name):
        return None


class TestOfferUnavailable(unittest.TestCase):
    def test_detects_closed_offer(self):
        page = FakePage(body_text="This offer is not available")
        self.assertTrue(_offer_unavailable(page))

    def test_detects_country_variant(self):
        page = FakePage(body_text="This offer is not available in your country")
        self.assertTrue(_offer_unavailable(page))

    def test_open_offer_returns_false(self):
        page = FakePage(body_text="Verify your student status and get 1 year free")
        self.assertFalse(_offer_unavailable(page))

    def test_empty_body_returns_false(self):
        page = FakePage(body_text="")
        self.assertFalse(_offer_unavailable(page))

    def test_evaluate_error_returns_false(self):
        page = FakePage()
        page.evaluate = mock.Mock(side_effect=RuntimeError("detached"))
        self.assertFalse(_offer_unavailable(page))


class TestCaptureOfferUrl(unittest.TestCase):
    def test_raises_when_offer_closed(self):
        page = FakePage(body_text="This offer is not available")
        with mock.patch("utils.google_login.human_pause"):
            with self.assertRaises(OfferNotAvailableError) as ctx:
                capture_offer_url(page)
        self.assertIn("not available", str(ctx.exception).lower())
        self.assertEqual(page.goto_calls, ["https://one.google.com/ai-student"])

    def test_returns_sheerid_url_when_open(self):
        page = FakePage(
            body_text="Verify your student status",
            url="https://services.sheerid.com/verify/67c8c14f5f17a83b745e3f82/"
                "?verificationId=abc123",
        )
        with mock.patch("utils.google_login.human_pause"):
            url = capture_offer_url(page)
        self.assertIn("sheerid.com", url)
        self.assertIn("verificationId=abc123", url)

    def test_returns_url_when_no_sheerid_but_open(self):
        page = FakePage(body_text="Verify your student status")
        with mock.patch("utils.google_login.human_pause"):
            url = capture_offer_url(page)
        self.assertEqual(url, "https://one.google.com/ai-student")


if __name__ == "__main__":
    unittest.main()