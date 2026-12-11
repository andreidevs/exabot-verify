"""Regression tests for the verification command handlers (fakes, no network)."""
import asyncio
import unittest

from handlers.verify_commands import (
    _handle_standard_verification,
    _progress_bar,
    _progress_percent,
    _step_failure_message,
    verify6_command,
)


class FakeMessage:
    def __init__(self):
        self.replies = []
        self.edits = []

    async def reply_text(self, text, parse_mode=None):
        self.replies.append(text)
        return self

    async def edit_text(self, text, parse_mode=None):
        self.edits.append(text)
        return self


class FakeUser:
    def __init__(self, user_id=100):
        self.id = user_id


class FakeUpdate:
    def __init__(self, user_id=100):
        self.effective_user = FakeUser(user_id)
        self.message = FakeMessage()


class FakeContext:
    def __init__(self, args):
        self.args = args


class FakeDB:
    def __init__(self, balance=10):
        self.balance = balance
        self.verification_records = []
        self.deduct_calls = 0
        self.refund_calls = 0

    def is_user_blocked(self, user_id):
        return False

    def user_exists(self, user_id):
        return True

    def get_user(self, user_id):
        return {"user_id": user_id, "balance": self.balance}

    def deduct_balance(self, user_id, amount):
        self.deduct_calls += 1
        self.balance -= amount
        return True

    def add_balance(self, user_id, amount):
        self.refund_calls += 1
        self.balance += amount
        return True

    def add_verification(self, user_id, vtype, url, status, result, verification_id=""):
        self.verification_records.append(
            {
                "user_id": user_id,
                "type": vtype,
                "url": url,
                "status": status,
                "verification_id": verification_id,
            }
        )
        return True


class FakeVerifier:
    """Stand-in verifier mimicking the BaseSheerIDVerifier contract."""

    result = {"success": True, "pending": True, "message": "ok"}
    created = 0
    closed = 0

    def __init__(self, verification_id):
        type(self).created += 1
        self.verification_id = verification_id
        self.closed = False

    @staticmethod
    def parse_verification_id(url):
        if "verificationId=" in url:
            return url.split("verificationId=")[1].split("&")[0]
        return None

    def verify(self, captcha_token=None):
        return dict(type(self).result)

    def check_problem(self, allow_email_loop=False):
        return None

    def check_step(self):
        return ""

    def open_browser(self, headless=False):
        return True

    def close(self):
        self.closed = True
        type(self).closed += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FailingVerifier(FakeVerifier):
    result = {"success": False, "message": "Step 2 error: invalidCaptchaToken"}


URL = "https://services.sheerid.com/verify/abc/?verificationId=cafe1234"


class StandardVerificationTests(unittest.TestCase):
    def setUp(self):
        FakeVerifier.created = 0
        FakeVerifier.closed = 0
        FailingVerifier.created = 0
        FailingVerifier.closed = 0

    def _run(self, verifier_class, db, update, context):
        asyncio.run(
            _handle_standard_verification(
                update,
                context,
                db,
                verifier_class,
                "/verify",
                "gemini_one_pro",
                "Gemini One Pro",
                verifier_class.parse_verification_id,
            )
        )

    def test_success_records_verification_type(self):
        """Regression: undefined `verification_type` used to raise NameError."""
        update = FakeUpdate()
        db = FakeDB()
        self._run(FakeVerifier, db, update, FakeContext([URL]))

        self.assertEqual(len(db.verification_records), 1)
        record = db.verification_records[0]
        self.assertEqual(record["type"], "gemini_one_pro")
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["verification_id"], "cafe1234")

    def test_verifier_is_closed(self):
        update = FakeUpdate()
        db = FakeDB()
        self._run(FakeVerifier, db, update, FakeContext([URL]))
        self.assertEqual(FakeVerifier.created, 1)
        self.assertEqual(FakeVerifier.closed, 1)

    def test_failure_refunds_credits(self):
        update = FakeUpdate()
        db = FakeDB()
        self._run(FailingVerifier, db, update, FakeContext([URL]))

        self.assertEqual(db.deduct_calls, 1)
        self.assertEqual(db.refund_calls, 1)
        self.assertEqual(db.balance, 10)
        self.assertEqual(db.verification_records[0]["status"], "failed")
        # CAPTCHA-specific guidance is shown
        self.assertTrue(any("CAPTCHA" in text for text in update.message.edits))

    def test_verifier_exception_refunds_credits(self):
        class ExplodingVerifier(FakeVerifier):
            def verify(self, captcha_token=None):
                raise RuntimeError("boom")

        update = FakeUpdate()
        db = FakeDB()
        self._run(ExplodingVerifier, db, update, FakeContext([URL]))

        self.assertEqual(db.refund_calls, 1)
        self.assertEqual(db.balance, 10)
        self.assertEqual(ExplodingVerifier.closed, 1)

    def test_invalid_url_is_rejected_before_deducting(self):
        update = FakeUpdate()
        db = FakeDB()
        self._run(FakeVerifier, db, update, FakeContext(["https://example.com/nope"]))

        self.assertEqual(db.deduct_calls, 0)
        self.assertTrue(any("Invalid SheerID URL" in t for t in update.message.replies))

    def test_insufficient_balance_is_rejected(self):
        update = FakeUpdate()
        db = FakeDB(balance=0)
        self._run(FakeVerifier, db, update, FakeContext([URL]))

        self.assertEqual(db.deduct_calls, 0)
        self.assertTrue(any("Insufficient credits" in t for t in update.message.replies))

    def test_missing_args_shows_usage(self):
        update = FakeUpdate()
        db = FakeDB()
        self._run(FakeVerifier, db, update, FakeContext([]))

        self.assertEqual(db.deduct_calls, 0)
        self.assertTrue(any("Usage:" in t for t in update.message.replies))

    def test_browser_lifecycle_runs_in_single_worker_thread(self):
        import threading

        main_tid = threading.get_ident()
        tids = {}

        class ThreadTrackingVerifier(FakeVerifier):
            def open_browser(self, headless=False):
                tids["open_browser"] = threading.get_ident()
                return True

            def check_problem(self, allow_email_loop=False):
                tids["check_problem"] = threading.get_ident()
                return None

            def check_step(self):
                tids["check_step"] = threading.get_ident()
                return ""

            def verify(self, captcha_token=None):
                tids["verify"] = threading.get_ident()
                return dict(type(self).result)

            def close(self):
                tids["close"] = threading.get_ident()
                super().close()

        update = FakeUpdate()
        db = FakeDB()
        self._run(ThreadTrackingVerifier, db, update, FakeContext([URL]))

        self.assertEqual(len(set(tids.values())), 1)
        self.assertNotEqual(tids["open_browser"], main_tid)

    def test_precheck_exception_does_not_refund_unspent_credits(self):
        class PrecheckBoomVerifier(FakeVerifier):
            def check_problem(self, allow_email_loop=False):
                raise RuntimeError("network timeout")

        update = FakeUpdate()
        db = FakeDB(balance=10)
        self._run(PrecheckBoomVerifier, db, update, FakeContext([URL]))

        self.assertEqual(db.deduct_calls, 0)
        self.assertEqual(db.refund_calls, 0)
        self.assertEqual(db.balance, 10)


class Verify6Tests(unittest.TestCase):
    def test_verify6_success_flow(self):
        class MilitaryVerifierFake(FakeVerifier):
            created = 0
            closed = 0

        # Patch the module-level verifier class used by verify6_command
        import handlers.verify_commands as vc

        original = vc.MilitaryVerifier
        vc.MilitaryVerifier = MilitaryVerifierFake
        try:
            update = FakeUpdate()
            db = FakeDB()
            asyncio.run(verify6_command(update, FakeContext([URL]), db))
        finally:
            vc.MilitaryVerifier = original

        self.assertEqual(len(db.verification_records), 1)
        self.assertEqual(db.verification_records[0]["type"], "chatgpt_military")
        self.assertEqual(db.verification_records[0]["verification_id"], "cafe1234")
        self.assertEqual(MilitaryVerifierFake.closed, 1)


class LinkPrecheckTests(unittest.TestCase):
    def test_closed_link_takes_no_credit(self):
        class ClosedVerifier(FakeVerifier):
            def check_problem(self, allow_email_loop=False):
                return "❌ This SheerID link is already closed.\nNo credit was taken."

        ClosedVerifier.created = 0
        update = FakeUpdate()
        db = FakeDB()
        asyncio.run(
            _handle_standard_verification(
                update,
                FakeContext([URL]),
                db,
                ClosedVerifier,
                "/verify",
                "gemini_one_pro",
                "Gemini One Pro",
                ClosedVerifier.parse_verification_id,
            )
        )

        self.assertEqual(db.deduct_calls, 0)
        self.assertEqual(ClosedVerifier.created, 1)
        self.assertTrue(any("already closed" in t for t in update.message.replies))

    def test_link_without_answers_still_runs(self):
        class SilentVerifier(FakeVerifier):
            def check_problem(self, allow_email_loop=False):
                return None

        SilentVerifier.created = 0
        update = FakeUpdate()
        db = FakeDB()
        asyncio.run(
            _handle_standard_verification(
                update,
                FakeContext([URL]),
                db,
                SilentVerifier,
                "/verify",
                "gemini_one_pro",
                "Gemini One Pro",
                SilentVerifier.parse_verification_id,
            )
        )

        self.assertEqual(db.deduct_calls, 1)
        self.assertEqual(SilentVerifier.created, 1)


class StepFailureMessageTests(unittest.TestCase):
    def _result(self, error_ids, step="collectStudentPersonalInfo"):
        return {
            "success": False,
            "message": "Step failed",
            "step_error": {
                "step": step,
                "http_status": 200,
                "current_step": "error",
                "error_ids": error_ids,
                "system_error_message": "The request is rejected due to fraud prevention rules.",
            },
        }

    def test_fraud_reject_is_one_short_message(self):
        text = _step_failure_message(self._result(["fraudRulesReject"]))

        self.assertIn("fraud rules refused", text)
        self.assertIn("offer page", text)
        self.assertIn("Refunded", text)
        self.assertNotIn("\u0627\u0644\u0631\u0627\u0628\u0637", text)  # English only
        self.assertNotIn("has closed that verification", text)
        # No status block, no advice list: one message the user can read.
        self.assertNotIn("HTTP status", text)
        self.assertNotIn("errorIds", text)
        self.assertLessEqual(len(text.splitlines()), 8)

    def test_other_error_still_reports_a_closed_link(self):
        text = _step_failure_message(self._result(["invalidStep"]))

        self.assertIn("has closed that verification", text)


class ProgressBarTests(unittest.TestCase):
    def test_the_bar_moves_forward_along_the_flow(self):
        start = _progress_percent("Checking the verification's current step with SheerID.")
        upload = _progress_percent("Uploading document 1/1 to SheerID storage.")
        finish = _progress_percent("Finalizing the document submission with SheerID.")

        self.assertLess(start, upload)
        self.assertLess(upload, finish)

    def test_the_bar_shows_the_percentage(self):
        self.assertIn("100%", _progress_bar(100))
        self.assertIn("0%", _progress_bar(0))
        self.assertEqual(_progress_bar(0).count("▰"), 0)
        self.assertEqual(_progress_bar(100).count("▱"), 0)


if __name__ == "__main__":
    unittest.main()
