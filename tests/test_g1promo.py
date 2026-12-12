"""Tests for g1promo.py, ultra0_opt._frida_device, and the /g1promo bot command.

No live Android device, network, or real adb/frida calls: ADB, login, and subprocess
layers are mocked cleanly.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS_DIR = os.path.join(_REPO_ROOT, "g1-acq-plus", "android-mumu-scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import g1promo
import ultra0_opt
from bot import register_handlers
from handlers.verify_commands import (
    _format_promo_output,
    _parse_promo_result,
    _promo_family,
    g1promo_command,
)
from telegram.ext import Application
from tests.test_android_spoof import FakeAdb, FakeResult, _patched_module
from utils import android_spoof


FIXTURE_PROFILES = {
    "Xiaomi17ProMax-Spoofer": {
        "title": "Xiaomi 17 Pro Max",
        "props": {
            "ro.product.model": "2509FPN0BC",
            "ro.product.brand": "Xiaomi",
            "ro.product.manufacturer": "Xiaomi",
        },
    },
    "Pixel10ProXL-Spoofer": {
        "title": "Google Pixel 10 Pro XL",
        "props": {
            "ro.product.model": "Pixel 10 Pro XL",
            "ro.product.brand": "google",
            "ro.product.manufacturer": "Google",
        },
    },
    "S26Ultra-Spoofer": {
        "title": "Samsung Galaxy S26 Ultra",
        "props": {
            "ro.product.model": "SM-S948B",
            "ro.product.brand": "samsung",
        },
    },
}


class G1PromoScriptTests(unittest.TestCase):
    def test_family_for_profile(self):
        self.assertEqual(g1promo.family_for_profile("Xiaomi17ProMax-Spoofer"), "xiaomi")
        self.assertEqual(g1promo.family_for_profile("PocoF7-Spoofer"), "xiaomi")
        self.assertEqual(g1promo.family_for_profile("RedmiNote14"), "xiaomi")
        self.assertEqual(g1promo.family_for_profile("BlackShark5"), "xiaomi")
        self.assertEqual(g1promo.family_for_profile("Leitzphone-Spoofer"), "xiaomi")
        self.assertEqual(g1promo.family_for_profile("Pixel10ProXL-Spoofer"), "pixel")
        self.assertEqual(g1promo.family_for_profile("S26Ultra-Spoofer"), "")
        self.assertEqual(g1promo.family_for_profile(""), "")
        self.assertEqual(g1promo.family_for_profile(None), "")

    def test_family_pools_counts(self):
        self.assertEqual(len(g1promo.FAMILY_POOLS["xiaomi"]["pools"]), 31)
        self.assertIn("g1.2tb.ai.3months_eft", g1promo.FAMILY_POOLS["xiaomi"]["pools"])
        self.assertIn("g1.2tb.ai.3months_eft.22", g1promo.FAMILY_POOLS["xiaomi"]["pools"])
        self.assertIn("g1.2tb.ai.3months_eft.30", g1promo.FAMILY_POOLS["xiaomi"]["pools"])
        self.assertEqual(len(g1promo.FAMILY_POOLS["pixel"]["pools"]), 27)
        self.assertIn("g1.2tb.ai.6months_eft", g1promo.FAMILY_POOLS["pixel"]["pools"])
        self.assertIn("g1.2tb.ai.6months_eft.26", g1promo.FAMILY_POOLS["pixel"]["pools"])

    def test_offer_scoring_and_selection_xiaomi(self):
        offers = [
            # Paid offer must be ignored even with matching brand/period
            {
                "product": "g1.2tb.ai.subs_variant",
                "id": "3months-eft-xiaomi-paid",
                "micros": "19990000",
                "period": "P3M",
            },
            # Pool match without brand keyword (score = 10 + 40 = 50)
            {
                "product": "g1.2tb.ai.3months_eft.22",
                "id": "eft-pool-22",
                "micros": "0",
                "period": "P3M",
            },
            # Brand + duration match on subs_variant (score = 5 + 100 + 50 + 40 = 195)
            {
                "product": "g1.2tb.ai.subs_variant",
                "id": "3months-eft-xiaomi-2026",
                "micros": "0",
                "period": "P3M",
            },
        ]
        self.assertEqual(g1promo.offer_score(offers[1], "xiaomi"), 50)
        self.assertEqual(g1promo.offer_score(offers[2], "xiaomi"), 195)
        best = g1promo.pick_offer(offers, "xiaomi")
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "3months-eft-xiaomi-2026")

    def test_offer_scoring_and_selection_pixel(self):
        offers = [
            {
                "product": "g1.2tb.ai.6months_eft.5",
                "id": "eft-6mo",
                "micros": "0",
                "period": "P6M",
            },
            {
                "product": "g1.2tb.ai.6months_eft",
                "id": "eft-6mo-pixel",
                "micros": "0",
                "period": "P6M",
            },
        ]
        best = g1promo.pick_offer(offers, "pixel")
        self.assertEqual(best["id"], "eft-6mo-pixel")

    def test_pick_offer_returns_none_when_no_zero_match(self):
        offers = [
            {"product": "g1.2tb.ai.3months_eft.1", "id": "3months-eft-xiaomi", "micros": "9990000", "period": "P3M"},
            {"product": "other.sku", "id": "unrelated", "micros": "0", "period": "P1M"},
        ]
        self.assertIsNone(g1promo.pick_offer(offers, "xiaomi"))

    def test_detect_family(self):
        with mock.patch.object(
            ultra0_opt,
            "sh",
            side_effect=lambda *args, **kw: "Xiaomi\n" if "manufacturer" in args[-1] else "\n",
        ):
            self.assertEqual(g1promo.detect_family(), "xiaomi")

        with mock.patch.object(
            ultra0_opt,
            "sh",
            side_effect=lambda *args, **kw: "Pixel 10 Pro XL\n" if "model" in args[-1] else "\n",
        ):
            self.assertEqual(g1promo.detect_family(), "pixel")

        with mock.patch.object(ultra0_opt, "sh", return_value="Samsung\n"):
            self.assertEqual(g1promo.detect_family(), "")

    def test_setup_frida_forward_respects_existing_env(self):
        with mock.patch.dict(os.environ, {"G1_FRIDA_REMOTE": "10.0.0.5:27042"}):
            with mock.patch.object(subprocess, "run") as mock_run:
                self.assertTrue(g1promo.setup_frida_forward())
                mock_run.assert_not_called()

    def test_setup_frida_forward_creates_tunnel(self):
        env_clean = dict(os.environ)
        env_clean.pop("G1_FRIDA_REMOTE", None)
        with mock.patch.dict(os.environ, env_clean, clear=True):
            with mock.patch.object(ultra0_opt, "SERIAL", "android:5555"):
                with mock.patch.object(
                    subprocess, "run", return_value=FakeResult(returncode=0)
                ) as mock_run:
                    self.assertTrue(g1promo.setup_frida_forward())
                    remote = os.environ.get("G1_FRIDA_REMOTE", "")
                    self.assertTrue(remote.startswith("127.0.0.1:"))
                    cmd = mock_run.call_args[0][0]
                    self.assertIn("forward", cmd)
                    self.assertIn("tcp:27042", cmd)

    def test_ultra0_opt_frida_device_remote_and_usb(self):
        fake_frida = mock.MagicMock()
        fake_mgr = mock.MagicMock()
        fake_frida.get_device_manager.return_value = fake_mgr

        with mock.patch.dict(sys.modules, {"frida": fake_frida}):
            with mock.patch.dict(os.environ, {"G1_FRIDA_REMOTE": "127.0.0.1:41234"}):
                dev = ultra0_opt._frida_device()
                fake_mgr.add_remote_device.assert_called_once_with("127.0.0.1:41234")
                self.assertEqual(dev, fake_mgr.add_remote_device.return_value)

            env_no_remote = dict(os.environ)
            env_no_remote.pop("G1_FRIDA_REMOTE", None)
            with mock.patch.dict(os.environ, env_no_remote, clear=True):
                dev = ultra0_opt._frida_device(timeout=7)
                fake_frida.get_usb_device.assert_called_once_with(timeout=7)
                self.assertEqual(dev, fake_frida.get_usb_device.return_value)


class PromoFormattingTests(unittest.TestCase):
    def test_promo_family_helper(self):
        self.assertEqual(_promo_family("Xiaomi17ProMax-Spoofer"), "xiaomi")
        self.assertEqual(_promo_family("Leitzphone-Spoofer"), "xiaomi")
        self.assertEqual(_promo_family("Pixel10ProXL-Spoofer"), "pixel")
        self.assertEqual(_promo_family("S26Ultra-Spoofer"), "auto")
        self.assertEqual(_promo_family(None), "auto")

    def test_parse_promo_result(self):
        out = 'some log\nG1PROMO_RESULT={"status":"dry_scan","family":"xiaomi","zero_offers":2}\ndone\n'
        parsed = _parse_promo_result(out)
        self.assertEqual(parsed["status"], "dry_scan")
        self.assertEqual(parsed["zero_offers"], 2)

        self.assertIsNone(_parse_promo_result("no result line here"))
        self.assertIsNone(_parse_promo_result("G1PROMO_RESULT={not-json"))
        self.assertIsNone(_parse_promo_result("G1PROMO_RESULT=[1,2,3]"))

    def test_format_promo_output_statuses(self):
        sub_out = (
            "[step] scanning\n"
            + 'G1PROMO_RESULT={"family":"xiaomi","status":"subscribed","sku":"g1.2tb.ai.subs_variant",'
            + '"offer_id":"3months-eft-xiaomi-2026","period":"P3M","zero_offers":1,'
            + '"expiry_before":"2026-12-12","expiry_after":"2027-03-12"}\n'
        )
        msg = _format_promo_output(0, sub_out, profile="Xiaomi17ProMax-Spoofer")
        self.assertIn("promo activated", msg.lower())
        self.assertIn("Xiaomi17ProMax-Spoofer", msg)
        self.assertIn("3months-eft-xiaomi-2026", msg)
        self.assertIn("2026-12-12 -> 2027-03-12", msg)
        self.assertNotIn("G1PROMO_RESULT=", msg)

        dry_out = (
            'G1PROMO_RESULT={"family":"pixel","status":"dry_scan","sku":"g1.2tb.ai.6months_eft",'
            + '"offer_id":"eft-6mo-pixel","period":"P6M","zero_offers":3}\n'
        )
        msg_dry = _format_promo_output(0, dry_out, profile="Pixel10ProXL-Spoofer")
        self.assertIn("dry scan", msg_dry.lower())
        self.assertIn("Best match: g1.2tb.ai.6months_eft / eft-6mo-pixel (P6M)", msg_dry)

        no_zero = 'G1PROMO_RESULT={"family":"xiaomi","status":"no_zero_offers","zero_offers":0}\n'
        self.assertIn("No $0 promo offers", _format_promo_output(1, no_zero))

        fallback = _format_promo_output(2, "adb missing\n")
        self.assertIn("exit 2", fallback)
        self.assertIn("adb missing", fallback)

    def test_format_promo_output_truncates_at_4000(self):
        huge = "A" * 10000
        msg = _format_promo_output(0, huge)
        self.assertLessEqual(len(msg), 4000)


class G1PromoCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.snapshot = os.path.join(self.tmp, "snap.json")
        self.adb = FakeAdb(props={"ro.product.model": "ruler"})
        self.patches = _patched_module(self.adb, self.snapshot, profiles=FIXTURE_PROFILES)
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _update(self, args, text=None):
        class Chat:
            type = "private"

        class Message:
            def __init__(self, msg_text):
                self.text = msg_text
                self.replies = []
                self.edits = []

            async def reply_text(self, body, parse_mode=None):
                self.replies.append(body)
                msg = Message(self.text)
                msg.replies = self.replies
                msg.edits = self.edits
                return msg

            async def edit_text(self, body, parse_mode=None):
                self.edits.append(body)
                return self

        class Update:
            pass

        u = Update()
        u.effective_chat = Chat()
        u.message = Message(text or ("/g1promo " + " ".join(args)))
        ctx = mock.Mock()
        ctx.args = args
        return u, ctx

    def test_invalid_usage_shows_format(self):
        u, ctx = self._update([])
        asyncio.run(g1promo_command(u, ctx, db=None))
        self.assertIn("Format: /g1promo", u.message.replies[0])

    def test_unknown_device_stops_early(self):
        u, ctx = self._update(["user@gmail.com:pass123:JBSWY3DPEHPK3PXP", "UnknownPhone99"])
        with mock.patch("utils.android_google_login.login_google") as mock_login:
            asyncio.run(g1promo_command(u, ctx, db=None))
            mock_login.assert_not_called()
        self.assertIn("Unknown device", u.message.replies[0])

    def test_live_flow_spoof_login_and_run_script(self):
        u, ctx = self._update(["user@gmail.com:pass123:JBSWY3DPEHPK3PXP", "Xiaomi17ProMax"])
        script_out = (
            "[step] family=xiaomi\n"
            'G1PROMO_RESULT={"family":"xiaomi","status":"subscribed","sku":"g1.2tb.ai.subs_variant",'
            '"offer_id":"3months-eft-xiaomi-2026","period":"P3M","zero_offers":1,'
            '"expiry_before":null,"expiry_after":"2027-03-12"}\n'
        )

        with mock.patch.dict(os.environ, {"ANDROID_ADB_HOST": "android:5555"}, clear=False):
            with mock.patch("utils.android_google_login.login_google", return_value="logged in") as m_login, \
                 mock.patch("utils.android_google_login.login_play_store", return_value="play ok") as m_play, \
                 mock.patch("utils.android_google_login.ensure_google_one", return_value="g1 ok") as m_g1, \
                 mock.patch("utils.android_google_login.full_prep", return_value="prep ok") as m_prep, \
                 mock.patch("subprocess.run", return_value=FakeResult(stdout=script_out, returncode=0)) as m_sub:
                asyncio.run(g1promo_command(u, ctx, db=None))

        # Spoof was applied on FakeAdb
        self.assertEqual(self.adb.props["ro.product.model"], "2509FPN0BC")
        m_login.assert_called_once_with("user@gmail.com", "pass123", "JBSWY3DPEHPK3PXP")
        m_play.assert_called_once_with("user@gmail.com", "pass123", "JBSWY3DPEHPK3PXP")
        m_g1.assert_called_once()
        m_prep.assert_called_once()

        cmd = m_sub.call_args[0][0]
        self.assertTrue(cmd[1].endswith("g1promo.py"))
        self.assertIn("--family", cmd)
        self.assertEqual(cmd[cmd.index("--family") + 1], "xiaomi")
        self.assertEqual(cmd[cmd.index("--wait") + 1], "120")
        self.assertEqual(cmd[cmd.index("--serial") + 1], "android:5555")
        self.assertNotIn("--dry", cmd)
        self.assertEqual(m_sub.call_args[1]["timeout"], 900)

        final_msg = u.message.edits[-1]
        self.assertIn("promo activated", final_msg.lower())
        self.assertIn("3months-eft-xiaomi-2026", final_msg)
        self.assertIn("none -> 2027-03-12", final_msg)

    def test_dry_flag_and_spoof_device_env_fallback(self):
        u, ctx = self._update(["user@gmail.com:pass123:JBSWY3DPEHPK3PXP", "--dry"])
        dry_out = (
            'G1PROMO_RESULT={"family":"pixel","status":"dry_scan","sku":"g1.2tb.ai.6months_eft",'
            '"offer_id":"eft-6mo-pixel","period":"P6M","zero_offers":2}\n'
        )
        with mock.patch.dict(
            os.environ,
            {"SPOOF_DEVICE": "Pixel10ProXL", "ANDROID_ADB_HOST": "android:5555"},
            clear=False,
        ):
            with mock.patch("utils.android_google_login.login_google", return_value="ok"), \
                 mock.patch("utils.android_google_login.login_play_store", return_value="ok"), \
                 mock.patch("utils.android_google_login.ensure_google_one", return_value="ok"), \
                 mock.patch("utils.android_google_login.full_prep", return_value="ok"), \
                 mock.patch("subprocess.run", return_value=FakeResult(stdout=dry_out, returncode=0)) as m_sub:
                asyncio.run(g1promo_command(u, ctx, db=None))

        cmd = m_sub.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--family") + 1], "pixel")
        self.assertIn("--dry", cmd)
        self.assertEqual(self.adb.props["ro.product.model"], "Pixel 10 Pro XL")
        self.assertIn("dry scan", u.message.edits[-1].lower())

    def test_no_device_and_no_env_skips_spoof_and_uses_auto_family(self):
        u, ctx = self._update(["--dry", "user@gmail.com:pass123:JBSWY3DPEHPK3PXP"])
        env_clean = dict(os.environ)
        env_clean.pop("SPOOF_DEVICE", None)
        env_clean["ANDROID_ADB_HOST"] = "android:5555"
        with mock.patch.dict(os.environ, env_clean, clear=True):
            with mock.patch.object(android_spoof, "apply_profile") as m_apply, \
                 mock.patch("utils.android_google_login.login_google", return_value="ok"), \
                 mock.patch("utils.android_google_login.login_play_store", return_value="ok"), \
                 mock.patch("utils.android_google_login.ensure_google_one", return_value="ok"), \
                 mock.patch("utils.android_google_login.full_prep", return_value="ok"), \
                 mock.patch(
                     "subprocess.run",
                     return_value=FakeResult(
                         stdout='G1PROMO_RESULT={"family":"xiaomi","status":"no_zero_offers","zero_offers":0}\n',
                         returncode=1,
                     ),
                 ) as m_sub:
                asyncio.run(g1promo_command(u, ctx, db=None))

        m_apply.assert_not_called()
        cmd = m_sub.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--family") + 1], "auto")
        self.assertIn("--dry", cmd)
        self.assertIn("No $0 promo offers", u.message.edits[-1])

    def test_subprocess_timeout_is_reported(self):
        u, ctx = self._update(["user@gmail.com:pass123:JBSWY3DPEHPK3PXP", "Xiaomi17ProMax"])
        with mock.patch("utils.android_google_login.login_google", return_value="ok"), \
             mock.patch("utils.android_google_login.login_play_store", return_value="ok"), \
             mock.patch("utils.android_google_login.ensure_google_one", return_value="ok"), \
             mock.patch("utils.android_google_login.full_prep", return_value="ok"), \
             mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="g1promo", timeout=900)):
            asyncio.run(g1promo_command(u, ctx, db=None))
        self.assertIn("Promo script failed", u.message.edits[-1])

    def test_bot_registers_g1promo_and_spoof(self):
        app = Application.builder().token("123456:TEST-TOKEN").build()
        register_handlers(app, object())
        commands = set()
        for group in app.handlers.values():
            for handler in group:
                commands.update(str(c).lower() for c in getattr(handler, "commands", set()))
        self.assertIn("g1promo", commands)
        self.assertIn("spoof", commands)


if __name__ == "__main__":
    unittest.main()
