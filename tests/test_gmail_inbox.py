import os
import tempfile
import unittest

from utils.gmail_inbox import app_password_for, configure_gmail_inbox


class TestAppPasswordFor(unittest.TestCase):
    KEYS = ("GMAIL_APP_PASSWORD", "GMAIL_APP_PASSWORD_FILE")

    def setUp(self):
        self._saved = {key: os.environ.get(key) for key in self.KEYS}

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_env_password_wins(self):
        os.environ["GMAIL_APP_PASSWORD"] = "abcd efgh ijkl mnop"
        os.environ["GMAIL_APP_PASSWORD_FILE"] = "/nonexistent/x.txt"
        self.assertEqual(app_password_for("someone@gmail.com"), "abcd efgh ijkl mnop")

    def test_file_password(self):
        os.environ.pop("GMAIL_APP_PASSWORD", None)
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
            fh.write("zzyy xxww vvuu ttss\n")
            path = fh.name
        os.environ["GMAIL_APP_PASSWORD_FILE"] = path
        self.assertEqual(app_password_for("someone@googlemail.com"), "zzyy xxww vvuu ttss")
        os.unlink(path)

    def test_missing_file(self):
        os.environ.pop("GMAIL_APP_PASSWORD", None)
        os.environ["GMAIL_APP_PASSWORD_FILE"] = "/nonexistent/x.txt"
        self.assertEqual(app_password_for("someone@gmail.com"), "")

    def test_non_gmail_and_empty(self):
        os.environ["GMAIL_APP_PASSWORD"] = "pw"
        self.assertEqual(app_password_for("student@illinois.edu"), "")
        self.assertEqual(app_password_for(""), "")


class TestConfigureGmailInbox(unittest.TestCase):
    KEYS = (
        "TEMP_EMAIL_PROVIDER",
        "IMAP_USER",
        "IMAP_PASSWORD",
        "IMAP_ADDRESS_MODE",
        "SHEERID_EMAIL_MODE",
        "TEMP_EMAIL_IMAP_FALLBACK",
    )

    def setUp(self):
        self._saved = {key: os.environ.get(key) for key in self.KEYS}
        os.environ["GMAIL_APP_PASSWORD"] = "abcd efgh ijkl mnop"
        os.environ["GMAIL_APP_PASSWORD_FILE"] = "/nonexistent/x.txt"

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_sets_imap_env(self):
        ok = configure_gmail_inbox({"email": "dapiceclarabelle@gmail.com"})
        self.assertTrue(ok)
        self.assertEqual(os.environ["TEMP_EMAIL_PROVIDER"], "imap")
        self.assertEqual(os.environ["IMAP_USER"], "dapiceclarabelle@gmail.com")
        self.assertEqual(os.environ["IMAP_PASSWORD"], "abcd efgh ijkl mnop")
        self.assertEqual(os.environ["IMAP_ADDRESS_MODE"], "base")

    def test_non_gmail_untouched(self):
        before = os.environ.get("TEMP_EMAIL_PROVIDER")
        ok = configure_gmail_inbox({"email": "student@illinois.edu"})
        self.assertFalse(ok)
        self.assertEqual(os.environ.get("TEMP_EMAIL_PROVIDER"), before)
        self.assertIsNone(os.environ.get("IMAP_USER"))

    def test_no_password(self):
        os.environ.pop("GMAIL_APP_PASSWORD", None)
        ok = configure_gmail_inbox({"email": "x@gmail.com"})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()