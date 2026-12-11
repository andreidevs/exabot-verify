import asyncio
import sys
import threading
import types
import unittest
from unittest.mock import patch

from utils import sheerid_browser
from utils.playwright_sync import (
    _get_thread_event_loop,
    clear_thread_event_loop,
    run_blocking,
)


class RunBlockingTests(unittest.TestCase):
    def test_runs_in_place_without_a_loop(self):
        result = run_blocking(threading.current_thread)
        self.assertIs(result, threading.current_thread())

    def test_moves_to_a_worker_thread_inside_a_loop(self):
        async def main():
            return run_blocking(
                lambda: (threading.current_thread(), _get_thread_event_loop())
            )

        thread, loop_in_worker = asyncio.run(main())
        self.assertIsNot(thread, threading.current_thread())
        self.assertTrue(thread.name.startswith("playwright-sync"))
        self.assertIsNone(loop_in_worker)

    def test_temporarily_clears_inactive_thread_loop_and_restores_it(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            seen_inside = run_blocking(_get_thread_event_loop)
            self.assertIsNone(seen_inside)
            self.assertIs(_get_thread_event_loop(), loop)
        finally:
            asyncio.set_event_loop(None)
            loop.close()

    def test_clear_thread_event_loop_does_not_touch_running_loop(self):
        async def main():
            running = asyncio.get_running_loop()
            returned = clear_thread_event_loop()
            self.assertIs(returned, running)
            self.assertIs(asyncio.get_running_loop(), running)

        asyncio.run(main())

    def test_browser_open_refuses_running_event_loop_without_breaking_it(self):
        async def main():
            running = asyncio.get_running_loop()
            browser = sheerid_browser.SheerIDBrowser(
                "abc", "https://services.sheerid.com/verify/?verificationId=abc"
            )
            with self.assertRaises(sheerid_browser.BrowserUnavailable):
                browser.open()
            self.assertIs(asyncio.get_running_loop(), running)

        asyncio.run(main())

    def test_k12_generate_teacher_png_uses_run_blocking_and_container_flags(self):
        from k12 import img_generator

        recorded = {"launch_kwargs": None, "page_closed": False, "browser_closed": False, "via_run_blocking": False}

        class FakeLocator:
            def screenshot(self, type="png"):
                return b"PNGDATA"

        class FakePage:
            def set_content(self, html, wait_until=None):
                pass

            def wait_for_timeout(self, ms):
                pass

            def locator(self, selector):
                return FakeLocator()

            def close(self):
                recorded["page_closed"] = True

        class FakeBrowser:
            def new_page(self, viewport=None):
                return FakePage()

            def close(self):
                recorded["browser_closed"] = True

        class FakeChromium:
            def launch(self, **kwargs):
                recorded["launch_kwargs"] = kwargs
                return FakeBrowser()

        class FakePlaywrightCM:
            def __enter__(self):
                return types.SimpleNamespace(chromium=FakeChromium())

            def __exit__(self, exc_type, exc, tb):
                return False

        fake_sync_api = types.ModuleType("playwright.sync_api")
        fake_sync_api.sync_playwright = lambda: FakePlaywrightCM()
        fake_playwright = types.ModuleType("playwright")
        fake_playwright.sync_api = fake_sync_api

        def spy_run_blocking(fn):
            recorded["via_run_blocking"] = True
            return fn()

        with patch.dict(
            sys.modules,
            {"playwright": fake_playwright, "playwright.sync_api": fake_sync_api},
        ), patch.object(img_generator, "run_blocking", side_effect=spy_run_blocking):
            result = img_generator.generate_teacher_png("Ada", "Lovelace")

        self.assertEqual(result, b"PNGDATA")
        self.assertTrue(recorded["via_run_blocking"])
        self.assertTrue(recorded["page_closed"])
        self.assertTrue(recorded["browser_closed"])
        args = recorded["launch_kwargs"].get("args", [])
        self.assertIn("--no-sandbox", args)
        self.assertIn("--disable-dev-shm-usage", args)


if __name__ == "__main__":
    unittest.main()
