"""Regression tests for the observed SheerID CAPTCHA failure.

The production log shows CapSolver returning a token while SheerID answers
HTTP 400 with ``errorIds: ["invalidCaptchaToken"]`` but *without* switching
``currentStep`` to ``"error"``. Those tests pin the behaviour that must not
regress:

* the failure is recognised from ``errorIds`` alone,
* the failed step is never reported as a success,
* the original rejection is terminal, even with a configured solver,
* solver success is reported separately from SheerID acceptance.
"""
import unittest

from utils import captcha_solver, platforms
from utils.sheerid_base import BaseSheerIDVerifier


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    @property
    def text(self):
        return str(self._payload)


class FakeHTTPClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.closed = False

    def request(self, method, url, json=None, headers=None, timeout=None):
        self.requests.append({"method": method, "url": url, "body": json})
        if not self.responses:
            raise AssertionError("unexpected extra request")
        return self.responses.pop(0)

    def close(self):
        self.closed = True


class FakeSolver:
    def __init__(self, token="solver-token", service="capsolver"):
        self.token = token
        self.service = service
        self.calls = 0
        self.last_solve = {
            "service": service,
            "task_type": "turnstile",
            "status": "solved",
            "provider_status": "ready",
            "task_id": "task-1",
            "token": True,
            "error": "",
        }

    def is_enabled(self):
        return True

    def solve_hcaptcha(self, sitekey=None, page_url=None):
        self.calls += 1
        return self.token


def sheerid_captcha_rejection():
    """The exact shape from the reported production log."""
    return {
        "verificationId": "6b17eb4346e74774b0ab26d0",
        "currentStep": "collectStudentPersonalInfo",
        "errorIds": ["invalidCaptchaToken"],
        "segment": "student",
        "subSegment": None,
        "locale": "en-US",
        "country": None,
        "created": 1796729667962,
        "updated": 1796729667962,
        "submissionUrl": (
            "https://services.sheerid.com/rest/v2/verification/"
            "6b17eb4346e74774b0ab26d0/step/collectStudentPersonalInfo"
        ),
        "instantMatchAttempts": 0,
        "availableStatuses": ["STUDENT_FULL_TIME", "STUDENT_PART_TIME"],
    }


class SheerIDErrorShapeTests(unittest.TestCase):
    def test_step_rejection_is_detected_without_currentStep_error(self):
        data = sheerid_captcha_rejection()
        self.assertTrue(BaseSheerIDVerifier._is_captcha_error(data))
        self.assertEqual(
            BaseSheerIDVerifier._error_ids(data), ["invalidCaptchaToken"]
        )

    def test_step_rejection_raises_even_with_http_200(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        with self.assertRaises(Exception) as ctx:
            verifier._check_step_error(sheerid_captcha_rejection(), "Step 2")
        self.assertIn("invalidCaptchaToken", str(ctx.exception))

    def test_empty_error_ids_do_not_raise(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        verifier._check_step_error(
            {"currentStep": "docUpload", "errorIds": []}, "Step 2"
        )

    def test_string_error_ids_are_normalised(self):
        self.assertEqual(
            BaseSheerIDVerifier._error_ids({"errorIds": "invalidCaptchaToken"}),
            ["invalidCaptchaToken"],
        )


class CaptchaRetryRegressionTests(unittest.TestCase):
    def _verifier(self, responses, solver):
        verifier = BaseSheerIDVerifier(
            verification_id="6b17eb4346e74774b0ab26d0", captcha_solver=solver
        )
        verifier._new_attempt()
        verifier._http_client = FakeHTTPClient(responses)
        self.addCleanup(verifier.close)
        return verifier

    def test_rejection_is_terminal(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [
                FakeResponse(sheerid_captcha_rejection(), 400),
                FakeResponse(sheerid_captcha_rejection(), 400),
            ],
            solver,
        )
        data, status = verifier._request(
            "POST",
            "https://services.sheerid.com/step",
            {"metadata": {}, "captchaToken": "solver-token"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(solver.calls, 0)
        self.assertEqual(len(verifier.http_client.requests), 1)
        self.assertTrue(verifier._captcha_rejected)
        self.assertFalse(verifier._captcha_accepted_by_sheerid)

    def test_no_retry_without_solver(self):
        verifier = self._verifier(
            [FakeResponse(sheerid_captcha_rejection(), 400)], None
        )
        data, _ = verifier._request(
            "POST", "https://services.sheerid.com/step", {"metadata": {}}
        )
        self.assertEqual(BaseSheerIDVerifier._error_ids(data), ["invalidCaptchaToken"])
        self.assertEqual(len(verifier.http_client.requests), 1)

    def test_no_token_injection_leaves_request_without_captcha(self):
        verifier = self._verifier([FakeResponse({"currentStep": "docUpload"})], None)
        metadata = verifier._prepare_captcha({})
        self.assertNotIn("captchaToken", metadata)
        self.assertEqual(verifier._captcha_body_fields(), {})

    def test_solver_receives_the_verification_page_url(self):
        class RecordingSolver(FakeSolver):
            def __init__(self):
                super().__init__()
                self.page_urls = []

            def solve_hcaptcha(self, sitekey=None, page_url=None):
                self.page_urls.append(page_url)
                return super().solve_hcaptcha(sitekey=sitekey, page_url=page_url)

        solver = RecordingSolver()
        verifier = self._verifier([], solver)
        metadata = {
            "refererUrl": (
                "https://services.sheerid.com/verify/67c8c14f5f17a83b745e3f82/"
                "?verificationId=6b17eb4346e74774b0ab26d0"
            )
        }
        verifier._prepare_captcha(metadata)
        # The token belongs to the request body, not to the metadata object.
        self.assertNotIn("captchaToken", metadata)
        self.assertEqual(
            verifier._captcha_body_fields(), {"captchaToken": "solver-token"}
        )
        self.assertEqual(solver.page_urls, [metadata["refererUrl"]])

    def test_failure_result_separates_solver_and_sheerid(self):
        solver = FakeSolver()
        verifier = self._verifier(
            [
                FakeResponse(sheerid_captcha_rejection(), 400),
                FakeResponse(sheerid_captcha_rejection(), 400),
            ],
            solver,
        )
        verifier._request(
            "POST",
            "https://services.sheerid.com/step",
            {"metadata": verifier._prepare_captcha({}), **verifier._captcha_body_fields()},
        )
        result = verifier._verification_failure(
            "Step 2 failed (status 400): {'errorIds': ['invalidCaptchaToken']}"
        )
        self.assertFalse(result["success"])
        self.assertTrue(result["captcha_rejected"])
        self.assertEqual(result["captcha_state"]["token_source"], "solver")
        self.assertEqual(result["captcha_state"]["solver_last_status"], "solved")
        self.assertFalse(result["captcha_state"]["retry_used"])
        self.assertEqual(solver.calls, 1)


class SolverStatusSemanticsTests(unittest.TestCase):
    def test_solver_records_token_without_claiming_target_acceptance(self):
        solver = captcha_solver.CaptchaSolver(
            service="capsolver", api_key="k", sitekey="0x4AAAAAAAAAA"
        )
        self.addCleanup(solver.close)
        solver._http_client = FakeSolverHTTP(
            [
                FakeResponse({"errorId": 0, "taskId": "task-1"}),
                FakeResponse(
                    {
                        "errorId": 0,
                        "status": "ready",
                        "solution": {"token": "ts-token"},
                        "cost": "0.002",
                    }
                ),
            ]
        )
        solver._sleep = lambda: None
        token = solver.solve_hcaptcha()
        self.assertEqual(token, "ts-token")
        self.assertEqual(solver.last_solve["status"], "solved")
        self.assertEqual(solver.last_solve["cost"], "0.002")
        self.assertEqual(solver.last_solve["create_requests"], 1)
        self.assertTrue(solver.last_solve["token"])
        self.assertEqual(solver.last_solve["task_type"], "turnstile")
        self.assertNotIn("api_key", solver.last_solve)

    def test_lost_create_response_does_not_reuse_cost_or_start_another_task(self):
        solver = captcha_solver.CaptchaSolver(service="capsolver", api_key="k", sitekey="s")
        self.addCleanup(solver.close)
        solver._sleep = lambda: None
        transport = FakeSolverHTTP([
            FakeResponse({"taskId": "first"}),
            FakeResponse({"status": "ready", "solution": {"token": "fixture"}, "cost": 0}),
            FakeResponse({}, 503),
        ])
        solver._http_client = transport
        with BaseSheerIDVerifier(captcha_solver=solver) as first:
            first._new_attempt()
            first._http_client = FakeHTTPClient([FakeResponse(sheerid_captcha_rejection(), 400)])
            _, status = first._request(
                "POST", "mock", {"metadata": first._prepare_captcha({}), **first._captcha_body_fields()}
            )
            self.assertEqual(status, 400)
            self.assertEqual(first.describe_captcha_state()["provider_reported_cost"], "0")
        with BaseSheerIDVerifier(captcha_solver=solver) as second:
            with self.assertRaisesRegex(ValueError, "no token"):
                second._prepare_captcha({})
                second._captcha_body_fields()
            state = second.describe_captcha_state()
            self.assertIsNone(state["provider_reported_cost"])
            self.assertFalse(state["captcha_rejected"])
            self.assertEqual(state["capsolver_create_requests"], 1)
            self.assertEqual(solver.last_solve["task_id"], "")
        self.assertEqual([call['url'].split('/')[-1] for call in transport.calls],
                         ['createTask', 'getTaskResult', 'createTask'])

    def test_ready_without_token_is_not_a_success(self):
        solver = captcha_solver.CaptchaSolver(
            service="capsolver", api_key="k", sitekey="s"
        )
        self.addCleanup(solver.close)
        solver._http_client = FakeSolverHTTP(
            [
                FakeResponse({"errorId": 0, "taskId": "task-1"}),
                FakeResponse({"errorId": 0, "status": "ready", "solution": {}}),
            ]
        )
        solver._sleep = lambda: None
        self.assertIsNone(solver.solve_hcaptcha())
        self.assertEqual(solver.last_solve["status"], "empty")
        self.assertFalse(solver.last_solve["token"])


class FakeSolverHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "json": json})
        return self.responses.pop(0)

    def close(self):
        pass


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


class PlatformCaptchaConfigTests(unittest.TestCase):
    def setUp(self):
        self._saved = {
            name: __import__("os").environ.get(name)
            for name in _CAPTCHA_ENV_NAMES
        }
        for name in self._saved:
            __import__("os").environ.pop(name, None)
        captcha_solver.reset_solver_cache()

    def tearDown(self):
        import os

        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        captcha_solver.reset_solver_cache()

    def test_per_platform_task_type_and_page_action(self):
        import os

        os.environ["CAPTCHA_TASK_TYPE"] = "hcaptcha"
        os.environ["CAPTCHA_TASK_TYPE_SPOTIFY"] = "turnstile"
        os.environ["CAPTCHA_PAGE_ACTION"] = "verify"
        os.environ["CAPTCHA_PAGE_ACTION_SPOTIFY"] = "submit"
        self.assertEqual(platforms.get_captcha_task_type("one"), "hcaptcha")
        self.assertEqual(platforms.get_captcha_task_type("spotify"), "turnstile")
        self.assertEqual(platforms.get_captcha_page_action("spotify"), "submit")

    def test_invalid_task_type_falls_back_to_auto(self):
        import os

        os.environ["CAPTCHA_TASK_TYPE"] = "not-a-captcha"
        self.assertEqual(platforms.get_captcha_task_type("one"), "auto")

    def test_unknown_service_is_not_ready(self):
        import os

        os.environ["CAPTCHA_SERVICE"] = "unknown-service"
        os.environ["CAPTCHA_API_KEY"] = "k"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "s"
        self.assertFalse(platforms.is_captcha_ready("one"))
        status = captcha_solver.describe_captcha_status("one")
        self.assertFalse(status["ready"])
        self.assertFalse(status["service_supported"])

    def test_per_platform_key_does_not_leak_to_other_platforms(self):
        import os

        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPTCHA_API_KEY_SPOTIFY"] = "spotify-key"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "site"
        self.assertTrue(platforms.is_captcha_ready("spotify"))
        self.assertFalse(platforms.is_captcha_ready("one"))
        self.assertFalse(captcha_solver.get_captcha_status("one")[1])
        self.assertTrue(captcha_solver.get_captcha_status("spotify")[1])

    def test_solver_factory_uses_platform_task_settings(self):
        import os

        os.environ["CAPTCHA_SERVICE"] = "capsolver"
        os.environ["CAPSOLVER_API_KEY"] = "k"
        os.environ["SHEERID_CAPTCHA_SITEKEY"] = "0x4AAAAAAAAAA"
        os.environ["CAPTCHA_TASK_TYPE_SPOTIFY"] = "turnstile"
        os.environ["CAPTCHA_PAGE_ACTION_SPOTIFY"] = "submit"
        solver = captcha_solver.build_solver("spotify")
        self.addCleanup(solver.close)
        self.assertEqual(solver.task_type, "turnstile")
        self.assertEqual(solver.page_action, "submit")
        self.assertEqual(solver.resolve_task_type(solver.sitekey), "turnstile")


class HandlerCaptchaOutcomeTests(unittest.TestCase):
    """The user-facing handler must not turn CAPTCHA rejection into success."""

    def test_progress_follows_actual_task_and_submission(self):
        import asyncio
        from unittest.mock import AsyncMock
        from handlers.verify_commands import _verify_with_progress

        solver = captcha_solver.CaptchaSolver(service="capsolver", api_key="k", sitekey="s")
        self.addCleanup(solver.close)
        solver._sleep = lambda: None
        solver._http_client = FakeSolverHTTP([
            FakeResponse({"taskId": "id"}),
            FakeResponse({"status": "ready", "solution": {"token": "fixture-secret"}}),
        ])

        class Verifier(BaseSheerIDVerifier):
            def verify(self, captcha_token=None):
                if captcha_token:
                    self.set_captcha_token(captcha_token)
                self._request(
                    "POST",
                    "mock",
                    {"metadata": self._prepare_captcha({}), **self._captcha_body_fields()},
                )
                return self._verification_failure("submission rejected")

        for token in (None, "manual-secret"):
            with Verifier(captcha_solver=solver) as verifier:
                verifier._new_attempt()
                verifier._http_client = FakeHTTPClient([FakeResponse(sheerid_captcha_rejection(), 400)])
                message = AsyncMock()
                result = asyncio.run(_verify_with_progress(verifier, token, message))
                edits = [call.args[0] for call in message.edit_text.await_args_list]
                self.assertIn(
                    "Step: Submitting information to SheerID; waiting for its response.",
                    edits[-1],
                )
                if token:
                    self.assertEqual(len(edits), 1)
                else:
                    self.assertEqual(len(edits), 4)
                    self.assertIn("Submitting one CapSolver task", edits[0])
                    self.assertIn("Waiting for CapSolver", edits[1])
                    self.assertIn("not validated", edits[2])
                self.assertNotIn("secret", str(edits))
                self.assertFalse(result["success"])
                self.assertEqual(result["rejection_details"]["http_status"], 400)
        self.assertEqual(len(solver._http_client.calls), 2)  # one task, one poll total

    def test_sheerid_rejection_is_reported_as_failure_and_refunded(self):
        import asyncio
        from handlers import verify_commands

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

        class FakeUpdate:
            def __init__(self):
                self.effective_user = type("U", (), {"id": 100})()
                self.message = FakeMessage()

        class FakeDB:
            def __init__(self):
                self.balance = 10
                self.refunds = 0
                self.records = []

            def is_user_blocked(self, user_id):
                return False

            def user_exists(self, user_id):
                return True

            def get_user(self, user_id):
                return {"user_id": user_id, "balance": self.balance}

            def deduct_balance(self, user_id, amount):
                self.balance -= amount
                return True

            def add_balance(self, user_id, amount):
                self.balance += amount
                self.refunds += 1
                return True

            def add_verification(self, *args):
                self.records.append(args)
                return True

        class RejectedVerifier:
            def __init__(self, verification_id):
                self.verification_id = verification_id

            @staticmethod
            def parse_verification_id(url):
                return "6b17eb4346e74774b0ab26d0"

            def verify(self, captcha_token=None):
                return {
                    "success": False,
                    "message": (
                        "Step 2 failed (status 400): "
                        "{'currentStep': 'collectStudentPersonalInfo', "
                        "'errorIds': ['invalidCaptchaToken']}"
                    ),
                    "verification_id": self.verification_id,
                    "captcha_rejected": True,
                    "captcha_state": {
                        "token_source": "solver",
                        "solver_last_status": "solved",
                        "solver_last_error": "",
                        "retry_used": False,
                    },
                }

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def check_problem(self, allow_email_loop=False):
                return None

            def check_step(self):
                return ""

            def open_browser(self, headless=False):
                return True

        update = FakeUpdate()
        db = FakeDB()
        context = type("C", (), {"args": ["https://services.sheerid.com/verify/x/?verificationId=6b17eb4346e74774b0ab26d0"]})()
        asyncio.run(
            verify_commands._handle_standard_verification(
                update,
                context,
                db,
                RejectedVerifier,
                "/verify3",
                "spotify_student",
                "Spotify Student",
                RejectedVerifier.parse_verification_id,
            )
        )
        self.assertEqual(db.refunds, 1)
        self.assertEqual(db.balance, 10)
        self.assertEqual(db.records[0][3], "failed")
        message = update.message.edits[-1]
        self.assertIn("SheerID rejected the CAPTCHA token", message)
        self.assertIn("solver returned a token", message)
        self.assertNotIn("submitted successfully", message)


if __name__ == "__main__":
    unittest.main()
