"""Tests for the central platform registry (program IDs and CAPTCHA settings)."""
import os
import unittest

from utils import platforms


class PlatformLookupTests(unittest.TestCase):
    def test_all_six_platforms_are_registered(self):
        self.assertEqual(
            set(platforms.platform_keys()),
            {"one", "k12", "spotify", "bolt", "youtube", "military"},
        )

    def test_lookup_by_key(self):
        platform = platforms.get_platform("spotify")
        self.assertIsNotNone(platform)
        self.assertEqual(platform.command, "/verify3")

    def test_lookup_by_command(self):
        platform = platforms.get_platform("/verify6")
        self.assertIsNotNone(platform)
        self.assertEqual(platform.key, "military")

    def test_lookup_by_display_name(self):
        platform = platforms.get_platform("Gemini One Pro")
        self.assertIsNotNone(platform)
        self.assertEqual(platform.key, "one")

    def test_unknown_platform_returns_none(self):
        self.assertIsNone(platforms.get_platform("does-not-exist"))

    def test_program_id_env_names(self):
        platform = platforms.get_platform("youtube")
        self.assertEqual(platform.program_id_env, "SHEERID_PROGRAM_ID_YOUTUBE")
        self.assertEqual(platform.sitekey_env, "SHEERID_CAPTCHA_SITEKEY_YOUTUBE")
        self.assertEqual(platform.service_env, "CAPTCHA_SERVICE_YOUTUBE")


class ProgramIdTests(unittest.TestCase):
    def setUp(self):
        self._saved = {}
        for platform in platforms.all_platforms():
            self._saved[platform.program_id_env] = os.environ.get(platform.program_id_env)
            platforms.clear_program_override(platform.key)

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        for platform in platforms.all_platforms():
            platforms.clear_program_override(platform.key)

    def test_validation(self):
        self.assertTrue(platforms.is_valid_program_id("67c8c14f5f17a83b745e3f82"))
        self.assertTrue(platforms.is_valid_program_id("67C8C14F5F17A83B745E3F82"))
        self.assertFalse(platforms.is_valid_program_id("short"))
        self.assertFalse(platforms.is_valid_program_id("zzzzzzzzzzzzzzzzzzzzzzzz"))
        self.assertFalse(platforms.is_valid_program_id(""))
        self.assertFalse(platforms.is_valid_program_id(None))

    def test_default_program_id_is_used(self):
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(source, "default")
        self.assertTrue(platforms.is_valid_program_id(program_id))

    def test_env_override_wins_over_default(self):
        os.environ["SHEERID_PROGRAM_ID_SPOTIFY"] = "63fd266996552d469aea40e1"
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(program_id, "63fd266996552d469aea40e1")
        self.assertEqual(source, "env")

    def test_invalid_env_override_is_ignored(self):
        os.environ["SHEERID_PROGRAM_ID_SPOTIFY"] = "not-a-program-id"
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(source, "default")
        self.assertTrue(platforms.is_valid_program_id(program_id))

    def test_runtime_override_wins_over_env(self):
        os.environ["SHEERID_PROGRAM_ID_SPOTIFY"] = "63fd266996552d469aea40e1"
        self.assertTrue(
            platforms.set_program_override("spotify", "68d47554aa292d20b9bec8f7")
        )
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(program_id, "68d47554aa292d20b9bec8f7")
        self.assertEqual(source, "override")

    def test_runtime_override_rejects_invalid_values(self):
        self.assertFalse(platforms.set_program_override("spotify", "nope"))
        self.assertIsNone(platforms.get_program_override("spotify"))

    def test_clear_override_falls_back_to_env(self):
        os.environ["SHEERID_PROGRAM_ID_SPOTIFY"] = "63fd266996552d469aea40e1"
        platforms.set_program_override("spotify", "68d47554aa292d20b9bec8f7")
        self.assertTrue(platforms.clear_program_override("spotify"))
        program_id, source = platforms.resolve_program_id("spotify")
        self.assertEqual(source, "env")

    def test_sync_overrides_from_settings(self):
        applied = platforms.sync_overrides_from_settings(
            {
                "SHEERID_PROGRAM_ID_ONE": "67c8c14f5f17a83b745e3f82",
                "SHEERID_PROGRAM_ID_K12": "invalid",
            }
        )
        self.assertEqual(applied, 1)
        program_id, source = platforms.resolve_program_id("one")
        self.assertEqual(source, "override")
        self.assertEqual(program_id, "67c8c14f5f17a83b745e3f82")
        self.assertEqual(platforms.resolve_program_id("k12")[1], "default")


_CAPTCHA_ENV_NAMES = (
    "CAPTCHA_SERVICE",
    "CAPTCHA_API_KEY",
    "CAPSOLVER_API_KEY",
    "SHEERID_CAPTCHA_SITEKEY",
    "CAPTCHA_TASK_TYPE",
    "CAPTCHA_PAGE_ACTION",
    "CAPTCHA_API_KEY_CAPSOLVER",
    "ANTICAPTCHA_API_KEY",
    "CAPMONSTER_API_KEY",
    "TWOCAPTCHA_API_KEY",
) + tuple(
    f"{prefix}_{suffix}"
    for suffix in ("ONE", "K12", "SPOTIFY", "BOLT", "YOUTUBE", "MILITARY")
    for prefix in (
        "CAPTCHA_SERVICE",
        "CAPTCHA_API_KEY",
        "SHEERID_CAPTCHA_SITEKEY",
        "CAPTCHA_TASK_TYPE",
        "CAPTCHA_PAGE_ACTION",
    )
)


class CaptchaSettingsTests(unittest.TestCase):
    def setUp(self):
        self._saved = {name: os.environ.get(name) for name in _CAPTCHA_ENV_NAMES}
        for name in _CAPTCHA_ENV_NAMES:
            os.environ.pop(name, None)

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_service_specific_api_key_wins(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPTCHA_API_KEY"] = "generic"
        os.environ["CAPSOLVER_API_KEY"] = "capsolver-key"
        self.assertEqual(platforms.get_api_key("capsolver"), "capsolver-key")

    def test_generic_api_key_is_used_as_fallback(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPTCHA_API_KEY"] = "generic"
        os.environ.pop("CAPSOLVER_API_KEY", None)
        self.assertEqual(platforms.get_api_key("capsolver"), "generic")

    def test_per_platform_service_override(self):
        os.environ["CAPTCHA_SERVICE"] = "2captcha"
        os.environ["CAPTCHA_SERVICE_SPOTIFY"] = "capsolver"
        self.assertEqual(platforms.get_captcha_service("spotify"), "capsolver")
        self.assertEqual(platforms.get_captcha_service("one"), "2captcha")

    def test_per_platform_sitekey_override(self):
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "global"
        os.environ["SHEERID_CAPTCHA_SITEKEY_SPOTIFY"] = "spotify-key"
        self.assertEqual(platforms.get_sitekey("spotify"), "spotify-key")
        self.assertEqual(platforms.get_sitekey("one"), "global")

    def test_per_platform_api_key_override(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPTCHA_API_KEY"] = "generic"
        os.environ["CAPTCHA_API_KEY_SPOTIFY"] = "spotify-key"
        try:
            self.assertEqual(
                platforms.get_api_key("capsolver", "spotify"), "spotify-key"
            )
            self.assertEqual(
                platforms.get_api_key("capsolver", "one"), "generic"
            )
        finally:
            os.environ.pop("CAPTCHA_API_KEY_SPOTIFY", None)

    def test_service_specific_key_env_vars_are_honoured(self):
        """ANTICAPTCHA_API_KEY / CAPMONSTER_API_KEY / TWOCAPTCHA_API_KEY are real settings."""
        os.environ.pop("CAPTCHA_API_KEY", None)
        os.environ.pop("CAPSOLVER_API_KEY", None)
        cases = (
            ("anticaptcha", "ANTICAPTCHA_API_KEY"),
            ("capmonster", "CAPMONSTER_API_KEY"),
            ("2captcha", "TWOCAPTCHA_API_KEY"),
        )
        for service, env_name in cases:
            with self.subTest(service=service):
                os.environ[env_name] = f"{service}-key"
                try:
                    self.assertEqual(platforms.get_api_key(service), f"{service}-key")
                finally:
                    os.environ.pop(env_name, None)

    def test_service_aliases_are_normalised(self):
        os.environ["CAPTCHA_SERVICE"] = "CapSolver.com"
        os.environ["CAPSOLVER_API_KEY"] = "alias-key"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "site"
        self.assertEqual(platforms.get_captcha_service("one"), "capsolver")
        self.assertEqual(platforms.get_api_key("capsolver"), "alias-key")
        self.assertTrue(platforms.is_captcha_ready("one"))

    def test_is_captcha_ready(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPTCHA_API_KEY"] = "key"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "site"
        self.assertTrue(platforms.is_captcha_ready("one"))
        os.environ.pop("SHEERID_CAPTCHA_SITEKEY")
        self.assertFalse(platforms.is_captcha_ready("one"))


class SolverFactoryTests(unittest.TestCase):
    """The factory used by every verifier must honour per-platform settings."""

    ENV_NAMES = (
        "CAPTCHA_SERVICE",
        "CAPTCHA_API_KEY",
        "CAPSOLVER_API_KEY",
        "SHEERID_CAPTCHA_SITEKEY",
        "CAPTCHA_API_KEY_SPOTIFY",
        "CAPTCHA_PAGE_ACTION",
        "CAPSOLVER_API_BASE",
    )

    def setUp(self):
        from utils import captcha_solver

        self.captcha_solver = captcha_solver
        self._saved = {name: os.environ.get(name) for name in self.ENV_NAMES}
        for name in self.ENV_NAMES:
            os.environ.pop(name, None)
        captcha_solver.reset_solver_cache()

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.captcha_solver.reset_solver_cache()

    def test_per_platform_api_key_reaches_the_solver(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPSOLVER_API_KEY"] = "global-key"
        os.environ["CAPTCHA_API_KEY_SPOTIFY"] = "spotify-key"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "site-key"

        self.assertEqual(
            self.captcha_solver.build_solver("spotify").api_key, "spotify-key"
        )
        self.assertEqual(self.captcha_solver.build_solver("one").api_key, "global-key")

    def test_solver_reads_page_action_and_timeouts(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPSOLVER_API_KEY"] = "k"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "s"
        os.environ["CAPTCHA_PAGE_ACTION"] = "checkout"
        os.environ["CAPSOLVER_API_BASE"] = "https://capsolver-proxy.internal/"

        solver = self.captcha_solver.build_solver("one")
        self.assertEqual(solver.page_action, "checkout")
        self.assertEqual(solver.capsolver_api_base, "https://capsolver-proxy.internal")

    def test_cached_solver_is_per_platform(self):
        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPSOLVER_API_KEY"] = "k"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "s"
        os.environ["CAPTCHA_API_KEY_SPOTIFY"] = "spotify-key"

        spotify = self.captcha_solver.get_solver("spotify")
        one = self.captcha_solver.get_solver("one")
        self.assertEqual(spotify.api_key, "spotify-key")
        self.assertEqual(one.api_key, "k")


class DescriptionTests(unittest.TestCase):
    def test_describe_platforms_covers_every_platform(self):
        descriptions = platforms.describe_platforms()
        self.assertEqual(len(descriptions), len(platforms.all_platforms()))
        for entry in descriptions:
            self.assertIn("program_id", entry)
            self.assertIn("program_id_source", entry)
            self.assertIn("captcha_service", entry)

    def test_verification_type_mapping(self):
        platform = platforms.platform_for_verification_type("chatgpt_military")
        self.assertIsNotNone(platform)
        self.assertEqual(platform.key, "military")
        self.assertIsNone(platforms.platform_for_verification_type("unknown_type"))


if __name__ == "__main__":
    unittest.main()