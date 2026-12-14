"""Tests for the saved-session Google login helper and per-account profiles."""
import os
import unittest
from unittest import mock

from utils import google_login


class _FakeLocator:
    def __init__(self, visible):
        self._visible = visible
        self.first = self

    def is_visible(self):
        return self._visible


class _FakePage:
    def __init__(self, landing_url, redirect_to=None, email_visible=False):
        self.url = landing_url
        self._redirect_to = redirect_to
        self._email_visible = email_visible
        self.goto_calls = []

    def goto(self, url, **kwargs):
        self.goto_calls.append(url)
        self.url = self._redirect_to or url

    def locator(self, selector):
        return _FakeLocator(self._email_visible)


class EnsureGoogleLoginTests(unittest.TestCase):
    def test_saved_session_skips_login(self):
        page = _FakePage("https://one.google.com/ai-student")
        with mock.patch.object(google_login, "login_google") as login:
            status = google_login.ensure_google_login(page, "a@b.c", "pw", "sec")
        self.assertEqual(status, "saved-session")
        login.assert_not_called()
        self.assertEqual(page.goto_calls, [google_login.OFFER_URL])

    def test_signin_redirect_triggers_login(self):
        page = _FakePage(
            "https://one.google.com/ai-student",
            redirect_to="https://accounts.google.com/signin/v2/identifier",
        )
        with mock.patch.object(google_login, "login_google", return_value="ok") as login:
            status = google_login.ensure_google_login(page, "a@b.c", "pw", "sec")
        self.assertEqual(status, "ok")
        login.assert_called_once()

    def test_email_field_triggers_login(self):
        page = _FakePage("https://one.google.com/ai-student", email_visible=True)
        with mock.patch.object(google_login, "login_google", return_value="ok") as login:
            google_login.ensure_google_login(page, "a@b.c", "pw", "sec")
        login.assert_called_once()


class ProfileDirTests(unittest.TestCase):
    def test_per_account_directories_differ(self):
        env = {"GOOGLE_ONE_PROFILE_DIR": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            d1 = google_login.profile_dir_for("DapiceClarabelle@gmail.com")
            d2 = google_login.profile_dir_for("other@gmail.com")
        self.assertNotEqual(d1, d2)
        self.assertIn("profile-google-dapiceclarabelle-", os.path.basename(d1))

    def test_env_override_wins(self):
        env = {"GOOGLE_ONE_PROFILE_DIR": "/tmp/custom-profile"}
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertEqual(google_login.profile_dir_for("a@b.c"), "/tmp/custom-profile")


if __name__ == "__main__":
    unittest.main()