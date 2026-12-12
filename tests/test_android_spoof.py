"""Tests for the SpoofingCollection integration (utils/android_spoof.py + /spoof).

No network and no real adb: the adb layer is faked. Profile data comes from the
real spoofing/devices.json submodule when present, otherwise from a fixture.
"""
import asyncio
import json
import os
import re
import tempfile
import unittest
from unittest import mock

from utils import android_spoof

FIXTURE_PROFILES = {
    "Pixel10ProXL-Spoofer": {
        "title": "Google Pixel 10 Pro XL",
        "props": {
            "ro.product.model": "Pixel 10 Pro XL",
            "ro.product.brand": "google",
            "ro.product.manufacturer": "Google",
            "ro.build.fingerprint": "google/mustang/mustang:16/x/y:user/release-keys",
            "ro.product.name": "",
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


class FakeResult:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class FakeAdb:
    """Mimics the subset of `adb` the spoof module uses."""

    def __init__(self, props=None):
        self.props = dict(props or {})
        self.setprop_scripts = []
        self.rooted = False

    def __call__(self, *args, timeout=30):
        if "root" in args:
            self.rooted = True
            return FakeResult()
        if "getprop" in args:
            return FakeResult(
                stdout="".join("[%s]: [%s]\n" % (k, v) for k, v in self.props.items())
            )
        if "shell" in args:
            script = args[-1]
            if script.startswith("id -u"):
                return FakeResult(stdout="0\n" if self.rooted else "2000\n")
            if "command -v resetprop" in script:
                return FakeResult(stdout="/data/local/tmp/resetprop\n")
            self.setprop_scripts.append(script)
            for key in re.findall(r"(?:/\S+/)?resetprop --delete (\S+)", script):
                self.props.pop(key, None)
            for key, value in re.findall(r"(?:setprop|(?:/\S+/)?resetprop) (\S+) '([^']*)'", script):
                self.props[key] = value
            return FakeResult()
        return FakeResult()


def _patched_module(fake_adb, snapshot_path, profiles=None):
    """Patch android_spoof's adb/snapshot/paths so no real device is touched."""
    tmp = tempfile.mkdtemp()
    devices_json = os.path.join(tmp, "devices.json")
    with open(devices_json, "w", encoding="utf-8") as fh:
        json.dump(profiles if profiles is not None else FIXTURE_PROFILES, fh)
    return (
        mock.patch.object(android_spoof, "_adb", fake_adb),
        mock.patch.object(android_spoof, "ensure_adb_connected", lambda target=None: "fake:5555"),
        mock.patch.object(android_spoof, "DEVICES_JSON", devices_json),
        mock.patch.object(android_spoof, "SNAPSHOT_PATH", snapshot_path),
        mock.patch.object(android_spoof, "_PROFILES_CACHE", None),
        mock.patch("time.sleep"),
    )


class ResolveProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = _patched_module(FakeAdb(), os.path.join(self.tmp, "snap.json"))
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_exact_and_case_insensitive(self):
        self.assertEqual(android_spoof.resolve_profile("Pixel10ProXL-Spoofer"), "Pixel10ProXL-Spoofer")
        self.assertEqual(android_spoof.resolve_profile("pixel10proxl-spoofer"), "Pixel10ProXL-Spoofer")
        self.assertEqual(android_spoof.resolve_profile("S26ULTRA"), "S26Ultra-Spoofer")

    def test_suffix_tolerant(self):
        self.assertEqual(android_spoof.resolve_profile("Pixel10ProXL"), "Pixel10ProXL-Spoofer")

    def test_title_substring(self):
        self.assertEqual(android_spoof.resolve_profile("samsung"), "S26Ultra-Spoofer")

    def test_unknown_and_empty(self):
        self.assertIsNone(android_spoof.resolve_profile(""))
        self.assertIsNone(android_spoof.resolve_profile("nope"))

    def test_ambiguous_substring(self):
        profiles = dict(FIXTURE_PROFILES)
        profiles["Xiaomi15-Spoofer"] = {"title": "Xiaomi 15", "props": {"ro.product.model": "X"}}
        profiles["Xiaomi15T-Spoofer"] = {"title": "Xiaomi 15T", "props": {"ro.product.model": "Y"}}
        with mock.patch.object(android_spoof, "load_profiles", return_value=profiles):
            # "15" is a substring of both Xiaomi15 and Xiaomi15T profiles
            self.assertIsNone(android_spoof.resolve_profile("15"))


class PropsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = _patched_module(FakeAdb(), os.path.join(self.tmp, "snap.json"))
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_props_skip_empty_values(self):
        props = android_spoof.props_for_profile("Pixel10ProXL-Spoofer")
        self.assertEqual(props["ro.product.model"], "Pixel 10 Pro XL")
        self.assertNotIn("ro.product.name", props)  # empty value in the fixture

    def test_unknown_profile_raises(self):
        with self.assertRaises(RuntimeError):
            android_spoof.props_for_profile("NoSuch-Spoofer")

    def test_list_profiles_sorted(self):
        names = [n for n, _ in android_spoof.list_profiles()]
        self.assertEqual(names, sorted(names))
        self.assertIn("Pixel10ProXL-Spoofer", names)

    def test_missing_devices_json(self):
        with mock.patch.object(android_spoof, "DEVICES_JSON", "/nonexistent/devices.json"):
            with mock.patch.object(android_spoof, "_PROFILES_CACHE", None):
                with self.assertRaises(RuntimeError):
                    android_spoof.load_profiles(force=True)


class ApplyResetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.snapshot = os.path.join(self.tmp, "snap.json")
        self.adb = FakeAdb(
            props={
                "ro.product.model": "ruler",
                "ro.product.brand": "redroid",
                "ro.build.fingerprint": "redroid/ruler/ruler:11/x:user/release-keys",
            }
        )
        self.patches = _patched_module(self.adb, self.snapshot)
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_apply_writes_snapshot_and_props(self):
        result = android_spoof.apply_profile("Pixel10ProXL-Spoofer")
        self.assertTrue(result["ok"])
        self.assertEqual(result["applied"], result["total"])
        self.assertEqual(result["mismatched"], [])
        # Snapshot holds the pre-spoof values.
        with open(self.snapshot, encoding="utf-8") as fh:
            snap = json.load(fh)
        self.assertEqual(snap["profile"], "Pixel10ProXL-Spoofer")
        self.assertEqual(snap["props"]["ro.product.model"], "ruler")
        # Device now reports the profile values.
        self.assertEqual(self.adb.props["ro.product.model"], "Pixel 10 Pro XL")
        self.assertEqual(self.adb.props["ro.product.brand"], "google")

    def test_apply_keeps_first_snapshot(self):
        android_spoof.apply_profile("Pixel10ProXL-Spoofer")
        android_spoof.apply_profile("S26Ultra-Spoofer")
        with open(self.snapshot, encoding="utf-8") as fh:
            snap = json.load(fh)
        self.assertEqual(snap["profile"], "Pixel10ProXL-Spoofer")
        self.assertEqual(snap["props"]["ro.product.model"], "ruler")

    def test_reset_restores_and_removes_snapshot(self):
        android_spoof.apply_profile("Pixel10ProXL-Spoofer")
        result = android_spoof.reset_profile()
        self.assertTrue(result["ok"])
        self.assertEqual(result["restored"], 4)  # fixture profile has 4 non-empty props
        self.assertFalse(os.path.exists(self.snapshot))
        self.assertEqual(self.adb.props["ro.product.model"], "ruler")
        self.assertEqual(self.adb.props["ro.product.brand"], "redroid")

    def test_reset_without_snapshot(self):
        result = android_spoof.reset_profile()
        self.assertTrue(result["note"])
        self.assertEqual(result["restored"], 0)

    def test_status_reports_current_props(self):
        st = android_spoof.status()
        self.assertTrue(st["connected"])
        self.assertEqual(st["props"]["ro.product.model"], "ruler")
        self.assertIsNone(st["snapshot"])
        android_spoof.apply_profile("S26Ultra-Spoofer")
        st = android_spoof.status()
        self.assertEqual(st["snapshot"]["profile"], "S26Ultra-Spoofer")

    def test_not_connected(self):
        with mock.patch.object(android_spoof, "ensure_adb_connected", lambda target=None: None):
            st = android_spoof.status()
            self.assertFalse(st["connected"])
            with self.assertRaises(RuntimeError):
                android_spoof.apply_profile("Pixel10ProXL-Spoofer")
            # reset without a snapshot is a no-op; with one it needs a device
            with open(self.snapshot, "w", encoding="utf-8") as fh:
                json.dump({"profile": "X", "props": {"ro.product.model": "y"}}, fh)
            with self.assertRaises(RuntimeError):
                android_spoof.reset_profile()

    def test_apply_from_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SPOOF_DEVICE", None)
            self.assertIsNone(android_spoof.apply_from_env())
        with mock.patch.dict(os.environ, {"SPOOF_DEVICE": "NoSuchDevice"}):
            self.assertIn("unknown profile", android_spoof.apply_from_env())
        with mock.patch.dict(os.environ, {"SPOOF_DEVICE": "pixel10proxl"}):
            msg = android_spoof.apply_from_env()
            self.assertIn("auto-spoof Pixel10ProXL-Spoofer", msg)
            self.assertEqual(self.adb.props["ro.product.model"], "Pixel 10 Pro XL")
        # Already applied -> no-op.
        with mock.patch.dict(os.environ, {"SPOOF_DEVICE": "pixel10proxl"}):
            self.assertIsNone(android_spoof.apply_from_env())


class SpoofCommandTests(unittest.TestCase):
    """Handler-level tests with fakes (no telegram objects beyond the fakes)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.snapshot = os.path.join(self.tmp, "snap.json")
        self.adb = FakeAdb(props={"ro.product.model": "ruler"})
        self.patches = _patched_module(self.adb, self.snapshot)
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        from handlers.verify_commands import spoof_command

        self.spoof_command = spoof_command

    def _update(self, args):
        class Chat:
            type = "private"

        class Message:
            def __init__(self):
                self.replies = []
                self.edits = []

            async def reply_text(self, text, parse_mode=None):
                self.replies.append(text)
                msg = Message()
                msg.replies = self.replies
                msg.edits = self.edits
                return msg

            async def edit_text(self, text, parse_mode=None):
                self.edits.append(text)
                return self

        class Update:
            pass

        u = Update()
        u.effective_chat = Chat()
        u.message = Message()
        context = mock.Mock()
        context.args = args
        return u, context

    def test_list_mode(self):
        u, ctx = self._update([])
        asyncio.run(self.spoof_command(u, ctx, db=None))
        text = u.message.replies[0]
        self.assertIn("Device spoofing", text)
        self.assertIn("Pixel10ProXL-Spoofer", text)
        self.assertIn("No profile applied", text)

    def test_apply_mode(self):
        u, ctx = self._update(["pixel10proxl"])
        asyncio.run(self.spoof_command(u, ctx, db=None))
        edited = u.message.edits[-1]
        self.assertIn("Spoof applied", edited)
        self.assertIn("Pixel 10 Pro XL", edited)
        self.assertEqual(self.adb.props["ro.product.model"], "Pixel 10 Pro XL")

    def test_off_mode(self):
        u, ctx = self._update(["pixel10proxl"])
        asyncio.run(self.spoof_command(u, ctx, db=None))
        self.assertIn("Spoof applied", u.message.edits[-1])
        u2, ctx2 = self._update(["off"])
        asyncio.run(self.spoof_command(u2, ctx2, db=None))
        self.assertIn("Restored original device props", u2.message.replies[0])
        self.assertEqual(self.adb.props["ro.product.model"], "ruler")

    def test_unknown_device(self):
        u, ctx = self._update(["definitely-not-a-device"])
        asyncio.run(self.spoof_command(u, ctx, db=None))
        self.assertIn("Unknown device", u.message.replies[0])


if __name__ == "__main__":
    unittest.main()