"""Tests for configuration helpers."""
import os
import unittest

import config


class EnvHelperTests(unittest.TestCase):
    def test_get_env_int_valid(self):
        os.environ["TEST_CFG_INT"] = "42"
        self.assertEqual(config._get_env_int("TEST_CFG_INT", 1), 42)

    def test_get_env_int_invalid_falls_back(self):
        os.environ["TEST_CFG_INT"] = "not-a-number"
        self.assertEqual(config._get_env_int("TEST_CFG_INT", 7), 7)

    def test_get_env_int_missing_falls_back(self):
        self.assertEqual(config._get_env_int("TEST_CFG_MISSING_INT", 3), 3)

    def test_get_env_bool_truthy_values(self):
        for raw in ("true", "1", "yes", "on", "TRUE", "Yes"):
            os.environ["TEST_CFG_BOOL"] = raw
            self.assertTrue(config._get_env_bool("TEST_CFG_BOOL"), raw)

    def test_get_env_bool_falsy_values(self):
        for raw in ("false", "0", "no", "off", "", "maybe"):
            os.environ["TEST_CFG_BOOL"] = raw
            self.assertFalse(config._get_env_bool("TEST_CFG_BOOL", True), raw)

    def test_get_env_str(self):
        os.environ["TEST_CFG_STR"] = "hello"
        self.assertEqual(config._get_env_str("TEST_CFG_STR", "dflt"), "hello")
        self.assertEqual(config._get_env_str("TEST_CFG_MISSING_STR", "dflt"), "dflt")

    def test_numeric_settings_are_ints(self):
        self.assertIsInstance(config.VERIFY_COST, int)
        self.assertIsInstance(config.CHECKIN_REWARD, int)
        self.assertIsInstance(config.INVITE_REWARD, int)
        self.assertIsInstance(config.REGISTER_REWARD, int)
        self.assertIsInstance(config.MYSQL_PORT, int)

    def test_module_importable_without_bot_token(self):
        """Importing config must not raise even when BOT_TOKEN is empty."""
        old = os.environ.pop("BOT_TOKEN", None)
        # An existing (empty) env var wins over .env because load_dotenv
        # does not override, so the assertion holds even when .env exists.
        os.environ["BOT_TOKEN"] = ""
        try:
            import importlib

            importlib.reload(config)
            self.assertEqual(config.BOT_TOKEN, "")
        finally:
            os.environ.pop("BOT_TOKEN", None)
            if old is not None:
                os.environ["BOT_TOKEN"] = old
            importlib.reload(config)


if __name__ == "__main__":
    unittest.main()
