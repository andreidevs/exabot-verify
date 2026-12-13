"""Tests for the shared SheerID verifier base class."""
import types
import unittest

from utils.sheerid_base import BaseSheerIDVerifier, SheerIDStepError


class ParseVerificationIdTests(unittest.TestCase):
    def test_parses_standard_url(self):
        url = "https://services.sheerid.com/verify/abc123/?verificationId=6929436b50d7dc18638890d0"
        self.assertEqual(
            BaseSheerIDVerifier.parse_verification_id(url),
            "6929436b50d7dc18638890d0",
        )

    def test_parses_case_insensitive(self):
        url = "https://x.example/?VerificationId=ABCDEF123456"
        self.assertEqual(BaseSheerIDVerifier.parse_verification_id(url), "ABCDEF123456")

    def test_returns_none_for_missing_id(self):
        self.assertIsNone(BaseSheerIDVerifier.parse_verification_id("https://example.com/"))
        self.assertIsNone(BaseSheerIDVerifier.parse_verification_id("not a url"))
        self.assertIsNone(BaseSheerIDVerifier.parse_verification_id(""))

    def test_rejects_non_hex_id(self):
        self.assertIsNone(
            BaseSheerIDVerifier.parse_verification_id("https://x/?verificationId=zzzz")
        )



class ExtractRewardCodeTests(unittest.TestCase):
    def test_reads_top_level_reward_code(self):
        self.assertEqual(
            BaseSheerIDVerifier.extract_reward_code({"rewardCode": "ABC-123"}), "ABC-123"
        )

    def test_reads_nested_reward_code(self):
        data = {"rewardData": {"rewardCode": "XYZ-9"}}
        self.assertEqual(BaseSheerIDVerifier.extract_reward_code(data), "XYZ-9")

    def test_returns_none_when_absent(self):
        self.assertIsNone(BaseSheerIDVerifier.extract_reward_code({"currentStep": "pending"}))
        self.assertIsNone(BaseSheerIDVerifier.extract_reward_code("not-a-dict"))
        self.assertIsNone(BaseSheerIDVerifier.extract_reward_code(None))


class LifecycleTests(unittest.TestCase):
    def test_context_manager_closes_client(self):
        with BaseSheerIDVerifier(verification_id="abc") as verifier:
            self.assertFalse(verifier._closed)
        self.assertTrue(verifier._closed)

    def test_closed_verifier_rejects_client_access(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        verifier.close()
        with self.assertRaises(RuntimeError):
            _ = verifier.http_client

    def test_set_captcha_token(self):
        with BaseSheerIDVerifier(verification_id="abc") as verifier:
            verifier.set_captcha_token("tok123")
            metadata = verifier._prepare_captcha({"a": 1})
            # SheerID expects captchaToken as a top-level body field, never
            # nested inside metadata.
            self.assertNotIn("captchaToken", metadata)
            self.assertEqual(metadata["a"], 1)
            self.assertEqual(
                verifier._captcha_body_fields(), {"captchaToken": "tok123"}
            )

    def test_captcha_body_fields_without_token_or_solver(self):
        with BaseSheerIDVerifier(verification_id="abc") as verifier:
            metadata = verifier._prepare_captcha({})
            self.assertNotIn("captchaToken", metadata)
            self.assertEqual(verifier._captcha_body_fields(), {})

    def test_check_step_error_raises(self):
        with BaseSheerIDVerifier(verification_id="abc") as verifier:
            with self.assertRaises(Exception):
                verifier._check_step_error(
                    {"currentStep": "error", "errorIds": ["invalidCaptchaToken"]},
                    "Step 2",
                )
            # Non-error payloads must not raise
            verifier._check_step_error({"currentStep": "docUpload"}, "Step 2")


class EmailTokenProviderTests(unittest.TestCase):
    """The code the user sends finishes the email step, not an inbox."""

    def _verifier(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        self.calls = []

        def fake_request(method, url, body=None):
            self.calls.append((method, url, body))
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request
        return verifier

    def test_the_user_code_is_submitted(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"

        data = verifier._complete_email_loop()

        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(self.calls[0][2], {"emailToken": "abc123"})

    def test_a_link_already_at_the_loop_uses_the_code(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"
        verifier._verification_state = lambda: ({"currentStep": "emailLoop"}, 200)

        data, _ = verifier.submit_collect_step("collectStudentPersonalInfo", {})

        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(self.calls[0][2], {"emailToken": "abc123"})

    def test_a_link_already_at_the_loop_is_marked_old(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"
        verifier._verification_state = lambda: (
            {
                "currentStep": "emailLoop",
                "collectStepData": {"email": "old.student@soma.edu.pl"},
            },
            200,
        )

        verifier.submit_collect_step("collectStudentPersonalInfo", {})

        self.assertTrue(verifier.email_loop_preexisting)
        self.assertEqual(verifier.email_loop_address, "old.student@soma.edu.pl")

    def test_a_new_address_is_used_for_a_link_already_at_the_loop(self):
        """The override moves the open loop, so its email goes to the user."""
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"
        verifier._verification_state = lambda: ({"currentStep": "emailLoop"}, 200)

        def fake_request(method, url, body=None):
            self.calls.append((method, url, body))
            if url.endswith("/emailAddressOverride"):
                return {"currentStep": "emailLoop", "canResendEmailLoop": True}, 200
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request

        verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"email": "new.student@soma.edu.pl"}
        )

        self.assertEqual(
            self.calls[0][2], {"emailAddress": "new.student@soma.edu.pl"}
        )
        self.assertFalse(verifier.email_loop_preexisting)
        self.assertEqual(verifier.email_loop_address, "new.student@soma.edu.pl")

    def test_a_refused_override_keeps_the_old_link_address(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"
        verifier._verification_state = lambda: (
            {
                "currentStep": "emailLoop",
                "collectStepData": {"email": "old.student@soma.edu.pl"},
            },
            200,
        )

        def fake_request(method, url, body=None):
            self.calls.append((method, url, body))
            if url.endswith("/emailAddressOverride"):
                return {"currentStep": "emailLoop", "errorIds": ["invalidField"]}, 400
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request

        data, _ = verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"email": "new.student@soma.edu.pl"}
        )

        self.assertEqual(data["currentStep"], "docUpload")
        self.assertTrue(verifier.email_loop_preexisting)
        self.assertEqual(verifier.email_loop_address, "old.student@soma.edu.pl")

    def test_an_override_that_finishes_the_loop_needs_no_code(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "never asked"
        verifier._verification_state = lambda: ({"currentStep": "emailLoop"}, 200)

        def fake_request(method, url, body=None):
            self.calls.append((method, url, body))
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request

        data, _ = verifier.submit_collect_step(
            "collectStudentPersonalInfo", {"email": "new.student@soma.edu.pl"}
        )

        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(len(self.calls), 1)

    def test_a_new_run_is_not_marked_old(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: "abc123"

        verifier._complete_email_loop()

        self.assertFalse(verifier.email_loop_preexisting)

    def test_the_address_is_found_anywhere_in_the_state(self):
        state = {
            "currentStep": "emailLoop",
            "steps": [{"name": "collect", "emailAddress": "a.b@school.edu.pl"}],
        }

        self.assertEqual(
            BaseSheerIDVerifier.address_in_state(state), "a.b@school.edu.pl"
        )
        self.assertEqual(BaseSheerIDVerifier.address_in_state({}), "")

    def test_the_second_field_name_is_tried(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        seen = []

        def fake_request(method, url, body=None):
            seen.append(body)
            if "emailToken" in body:
                return {"currentStep": "emailLoop", "errorIds": ["invalidStep"]}, 400
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request

        data = verifier._submit_email_token("abc123")

        self.assertEqual(data["currentStep"], "docUpload")
        self.assertEqual(seen, [{"emailToken": "abc123"}, {"token": "abc123"}])

    def test_a_refused_code_is_asked_again(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        answers = iter(["111", "222"])
        verifier.email_token_provider = lambda: next(answers)

        def fake_request(method, url, body=None):
            if body.get("emailToken") == "111":
                return {"currentStep": "emailLoop", "errorIds": ["invalidStep"]}, 400
            return {"currentStep": "docUpload"}, 200

        verifier._request = fake_request

        data = verifier._complete_email_loop()

        self.assertEqual(data["currentStep"], "docUpload")

    def test_a_second_bad_code_ends_the_run(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        calls = []

        def provider():
            calls.append(1)
            return "111"

        verifier.email_token_provider = provider
        verifier._request = lambda method, url, body=None: (
            {"currentStep": "emailLoop", "errorIds": ["invalidStep"]},
            400,
        )

        with self.assertRaises(SheerIDStepError):
            verifier._complete_email_loop()

        self.assertEqual(len(calls), 2)

    def test_no_code_in_time_is_explained(self):
        verifier = self._verifier()
        verifier.email_token_provider = lambda: None

        with self.assertRaises(SheerIDStepError) as caught:
            verifier._complete_email_loop()

        self.assertIn("not received from the user", str(caught.exception))
        self.assertEqual(self.calls, [])


class LinkProblemTests(unittest.TestCase):
    def _verifier(self, state, status=200):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        verifier._verification_state = lambda: (state, status)
        return verifier

    def test_closed_link_is_explained(self):
        text = self._verifier(
            {"currentStep": "error", "errorIds": ["fraudRulesReject"]}
        )._link_problem_from_state()

        self.assertIn("already closed", text)
        self.assertIn("No credit was taken", text)

    def test_email_loop_link_is_refused(self):
        text = self._verifier({"currentStep": "emailLoop"})._link_problem_from_state()

        self.assertIn("waiting for an email code", text)

    def test_email_loop_link_is_usable_when_the_user_supplies_the_code(self):
        self.assertIsNone(
            self._verifier({"currentStep": "emailLoop"})._link_problem_from_state(
                allow_email_loop=True
            )
        )

    def test_fresh_link_is_usable(self):
        self.assertIsNone(
            self._verifier({"currentStep": "collectStudentPersonalInfo"})
            ._link_problem_from_state()
        )

    def test_network_problem_does_not_block(self):
        self.assertIsNone(self._verifier(None, 500)._link_problem_from_state())

    def test_unknown_link_is_refused(self):
        text = self._verifier(None, 404)._link_problem_from_state()

        self.assertIn("does not know this link", text)


class BrowserStepGuardTests(unittest.TestCase):
    """A browser-checked step must never leave through the HTTP client."""

    def _verifier(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        sent = []

        def fake_request(**kwargs):
            sent.append(kwargs)
            return types.SimpleNamespace(
                status_code=200,
                json=lambda: (_ for _ in ()).throw(ValueError("not json")),
                text="",
            )

        verifier._http_client = types.SimpleNamespace(request=fake_request)
        return verifier, sent

    def test_step_is_refused_when_the_browser_is_gone(self):
        verifier, sent = self._verifier()
        verifier._browser_required = True
        verifier._browser = None

        with self.assertRaises(RuntimeError) as caught:
            verifier._send_request(
                "POST", "https://x/step/emailLoop", {"emailToken": "t"}
            )

        self.assertIn("browser closed", str(caught.exception))
        self.assertEqual(sent, [])

    def test_step_without_a_browser_is_unchanged(self):
        verifier, sent = self._verifier()
        verifier._browser_required = False

        verifier._send_request(
            "POST", "https://x/step/collectStudentPersonalInfo", {"a": 1}
        )

        self.assertEqual(len(sent), 1)


class EmailLinkTests(unittest.TestCase):
    """The link in SheerID's email is opened in the browser before the post."""

    def _verifier(self, state):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        opened = []
        verifier._browser = types.SimpleNamespace(goto=opened.append)
        verifier._verification_state = lambda: (state, 200)
        posted = []

        def fake_send(*args, **kwargs):
            posted.append(args)
            return {"currentStep": "docUpload"}, 200

        verifier._send_request = fake_send
        return verifier, opened, posted

    def test_link_finishes_the_step_without_posting(self):
        verifier, opened, posted = self._verifier({"currentStep": "docUpload"})

        result = verifier._submit_email_token("tok", link="https://x/?emailToken=tok")

        self.assertEqual(opened, ["https://x/?emailToken=tok"])
        self.assertEqual(result["currentStep"], "docUpload")
        self.assertEqual(posted, [])

    def test_refused_link_falls_back_to_the_token_post(self):
        verifier, opened, posted = self._verifier(
            {"currentStep": "error", "errorIds": ["fraudRulesReject"]}
        )

        result = verifier._submit_email_token("tok", link="https://x/?emailToken=tok")

        self.assertEqual(len(opened), 1)
        self.assertEqual(len(posted), 1)
        self.assertEqual(result["currentStep"], "docUpload")


class BrowserLifecycleAndPreflightTests(unittest.TestCase):
    """Проверка жизненного цикла браузера, preflight и кеширования проверки IP."""

    def test_preflight_does_not_rotate_proxy_when_browser_is_open(self):
        verifier = BaseSheerIDVerifier(
            verification_id="abc",
            program_id="prog",
            proxy="http://user-test:pass@gate.decodo.com:7000",
        )
        self.addCleanup(verifier.close)
        verifier._browser = types.SimpleNamespace(viewport={"width": 1440, "height": 900})
        initial_session = verifier.session_id
        initial_proxy = verifier.proxy
        calls = []

        def fake_ipinfo():
            calls.append(1)
            return {"ip": "1.2.3.4", "country": "DE", "org": "AS12345 Example", "timezone": "Europe/Berlin"}

        verifier._fetch_ipinfo = fake_ipinfo

        with self.assertRaises(RuntimeError):
            verifier.preflight()

        self.assertEqual(verifier.session_id, initial_session)
        self.assertEqual(verifier.proxy, initial_proxy)
        self.assertEqual(len(calls), 1)

    def test_open_browser_populates_real_ua_before_preflight_and_closes_on_missing_id(self):
        from unittest.mock import patch

        closed = []

        class FakeBrowser:
            def __init__(self, vid, url, **kwargs):
                self.verification_id = vid
                self.url = url
                self.viewport = {"width": 1440, "height": 900}
                self.timezone_id = "America/New_York"
                self.cookies = []

            def open(self):
                return self

            def read_identity(self):
                return {
                    "user_agent": "Mozilla/5.0 Chrome/136.0.0.0",
                    "accept_language": "en-US,en",
                    "sec_ch_ua": '"Google Chrome";v="136"',
                    "sec_ch_ua_platform": '"Windows"',
                }

            def warm_up(self):
                pass

            def ensure_origin(self, target_url, fallback_url=None):
                return True

            def extract_verification_id(self):
                return None

            def _refresh_cookies(self):
                pass

            def close(self):
                closed.append(True)

        verifier = BaseSheerIDVerifier(verification_id=None, program_id="prog")
        self.addCleanup(verifier.close)
        verifier._fetch_ipinfo = lambda: {
            "ip": "8.8.4.4",
            "country": "US",
            "org": "AS7922 Comcast Cable",
            "timezone": "America/New_York",
        }

        with patch("utils.sheerid_browser.open_ctx", side_effect=FakeBrowser):
            with self.assertRaises(RuntimeError):
                verifier.open_browser(headless=True)

        # Браузер должен закрыться при ошибке извлечения verificationId,
        # а attempt_log должен успеть записать реальный UA до падения.
        self.assertEqual(closed, [True])
        self.assertIsNone(verifier._browser)
        self.assertEqual(verifier.attempt_log.get("ua"), "Mozilla/5.0 Chrome/136.0.0.0")
        self.assertNotEqual(verifier.ua_consistency_hash, "e3b0c44298fc1c14")

    def test_check_exit_ip_stable_uses_ttl_and_respects_force(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        verifier.exit_ip = "203.0.113.10"
        calls = []

        def fake_ipinfo():
            calls.append(1)
            return {"ip": "203.0.113.10", "country": "US", "org": "AS7922 Comcast"}

        verifier._fetch_ipinfo = fake_ipinfo

        # Первый вызов идёт в сеть, повторный в пределах TTL берётся из кеша.
        self.assertTrue(verifier.check_exit_ip_stable())
        self.assertTrue(verifier.check_exit_ip_stable())
        self.assertEqual(len(calls), 1)

        # force=True принудительно проверяет IP.
        self.assertTrue(verifier.check_exit_ip_stable(force=True))
        self.assertEqual(len(calls), 2)

    def test_check_problem_then_check_step_issues_single_state_get(self):
        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        calls = []

        def fake_state():
            calls.append(1)
            return {"currentStep": "collectStudentPersonalInfo"}, 200

        verifier._verification_state = fake_state

        self.assertIsNone(verifier.check_problem())
        self.assertEqual(verifier.check_step(), "collectStudentPersonalInfo")
        self.assertEqual(len(calls), 1)

    def test_brightdata_isp_zone_omits_state_and_rebuilds_session_on_retry(self):
        isp = BaseSheerIDVerifier(
            verification_id="abc",
            proxy="http://brd-customer-c1-zone-isp_proxy1:secret@brd.superproxy.io:33335",
        )
        self.addCleanup(isp.close)
        first_session = isp.session_id
        self.assertIn(f"-session-{first_session}-country-us:secret@", isp.proxy)
        self.assertNotIn("-state-", isp.proxy)

        isp.session_id = "newsession123456"
        isp._apply_session_proxy()
        self.assertIn("-session-newsession123456-country-us:secret@", isp.proxy)
        self.assertNotIn(first_session, isp.proxy)
        self.assertNotIn("-state-", isp.proxy)

        resi = BaseSheerIDVerifier(
            verification_id="abc",
            proxy="http://brd-customer-c1-zone-residential1:secret@brd.superproxy.io:33335",
        )
        self.addCleanup(resi.close)
        self.assertIn("-country-us-state-ny:secret@", resi.proxy)

    def test_set_target_state_formats_decodo_state_and_skips_proxy_rebuild_when_browser_open(self):
        verifier = BaseSheerIDVerifier(
            verification_id="abc",
            proxy="http://user-test:pass@gate.decodo.com:7000",
        )
        self.addCleanup(verifier.close)
        verifier.set_target_state("NH")
        self.assertEqual(verifier.target_state, "nh")
        self.assertEqual(verifier.timezone, "America/New_York")
        self.assertIn("-state-us_new_hampshire:pass@", verifier.proxy)

        # После запуска браузера повторный set_target_state не должен менять прокси у httpx.
        proxy_before = verifier.proxy
        verifier._browser = types.SimpleNamespace(viewport={"width": 1440, "height": 900})
        verifier.set_target_state("CA")
        self.assertEqual(verifier.proxy, proxy_before)

    def test_preflight_rejects_business_asn_and_rotates_until_residential_ip(self):
        verifier = BaseSheerIDVerifier(
            verification_id="abc",
            proxy="http://user-test:pass@gate.decodo.com:7000",
        )
        self.addCleanup(verifier.close)
        responses = [
            {
                "ip": "100.1.1.1",
                "country": "US",
                "region": "New Hampshire",
                "org": "AS5650 Verizon Business",
                "timezone": "America/New_York",
            },
            {
                "ip": "100.1.1.2",
                "country": "US",
                "region": "New Hampshire",
                "org": "AS7922 Comcast Cable Communications, LLC",
                "timezone": "America/New_York",
            },
        ]
        seen_sessions = []

        def fake_ipinfo():
            seen_sessions.append(verifier.session_id)
            return responses.pop(0)

        verifier._fetch_ipinfo = fake_ipinfo
        self.assertTrue(verifier.preflight())
        self.assertEqual(len(seen_sessions), 2)
        self.assertNotEqual(seen_sessions[0], seen_sessions[1])
        self.assertEqual(verifier.exit_ip, "100.1.1.2")
        self.assertIn("Comcast", verifier.exit_org)

    def test_check_ipinfo_policy_respects_allowlist_and_strict_state(self):
        from unittest.mock import patch

        verifier = BaseSheerIDVerifier(verification_id="abc")
        self.addCleanup(verifier.close)
        verifier.target_state = "az"

        # Бизнес-ASN отклоняется по умолчанию.
        self.assertIsNotNone(
            verifier._check_ipinfo_policy(
                {"country": "US", "region": "Arizona", "org": "AS5650 Verizon Business"}
            )
        )
        # Домашний провайдер проходит.
        self.assertIsNone(
            verifier._check_ipinfo_policy(
                {"country": "US", "region": "Arizona", "org": "AS22773 Cox Communications, LLC"}
            )
        )
        # При PROXY_ALLOWED_ORG_KEYWORDS и PROXY_STRICT_STATE=1 проверяются оба фильтра.
        with patch.dict(
            "os.environ",
            {"PROXY_ALLOWED_ORG_KEYWORDS": "comcast,cox", "PROXY_STRICT_STATE": "1"},
        ):
            self.assertIsNone(
                verifier._check_ipinfo_policy(
                    {"country": "US", "region": "Arizona", "org": "AS22773 Cox Communications, LLC"}
                )
            )
            self.assertIsNotNone(
                verifier._check_ipinfo_policy(
                    {"country": "US", "region": "Texas", "org": "AS22773 Cox Communications, LLC"}
                )
            )
            self.assertIsNotNone(
                verifier._check_ipinfo_policy(
                    {"country": "US", "region": "Arizona", "org": "AS15108 Allo Communications LLC"}
                )
            )

    def test_send_request_recovers_browser_522_by_reopening_on_fresh_proxy(self):
        verifier = BaseSheerIDVerifier(
            verification_id="abc",
            program_id="prog",
            proxy="http://user-test:pass@gate.decodo.com:7000",
        )
        self.addCleanup(verifier.close)
        post_calls = []
        reopened = []

        class FakeBrowser:
            headless = True

            def __init__(self, reply):
                self._reply = reply

            def post_json(self, url, body):
                post_calls.append(url)
                return self._reply

            def close(self):
                pass

        verifier._browser = FakeBrowser(("<html>522</html>", 522))

        def fake_reopen():
            reopened.append(True)
            verifier._browser = FakeBrowser(({"currentStep": "emailLoop"}, 200))
            return True

        verifier._reopen_browser_on_fresh_proxy = fake_reopen
        verifier._verification_state = lambda: ({"currentStep": "collectStudentPersonalInfo"}, 200)

        data, status = verifier._send_request(
            "POST",
            "https://services.sheerid.com/rest/v2/verification/abc/step/collectStudentPersonalInfo",
            {"firstName": "Ada"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["currentStep"], "emailLoop")
        self.assertEqual(reopened, [True])
        self.assertEqual(len(post_calls), 2)

    def test_send_request_skips_duplicate_post_if_step_already_advanced_after_522(self):
        verifier = BaseSheerIDVerifier(
            verification_id="abc",
            program_id="prog",
            proxy="http://user-test:pass@gate.decodo.com:7000",
        )
        self.addCleanup(verifier.close)
        post_calls = []

        class FakeBrowser:
            headless = True

            def post_json(self, url, body):
                post_calls.append(url)
                return ("<html>522</html>", 522)

            def close(self):
                pass

        verifier._browser = FakeBrowser()
        verifier._reopen_browser_on_fresh_proxy = lambda: True
        verifier._verification_state = lambda: ({"currentStep": "emailLoop"}, 200)

        data, status = verifier._send_request(
            "POST",
            "https://services.sheerid.com/rest/v2/verification/abc/step/collectStudentPersonalInfo",
            {"firstName": "Ada"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["currentStep"], "emailLoop")
        self.assertEqual(len(post_calls), 1)

    def test_proxy_session_matches_decodo_url_and_locks_state(self):
        from unittest import mock
        from utils import proxy_session

        base = "http://user-demo:secret@gate.decodo.com:7000"
        with mock.patch.dict("os.environ", {"SHEERID_PROXY": base}):
            rec_ca = proxy_session.create_session(9001, "CA")
            self.assertIn("-state-us_california", rec_ca["proxy"])
            self.assertNotIn("-state-ca", rec_ca["proxy"])

            verifier = BaseSheerIDVerifier(
                verification_id="abc",
                program_id="prog",
                proxy=base,
            )
            self.addCleanup(verifier.close)
            verifier.set_target_state("NY")
            proxy_session.apply_to_verifier(verifier, 9001)
            self.assertEqual(verifier.proxy, rec_ca["proxy"])
            self.assertTrue(verifier.lock_session)
            # После привязки сессии выбор вуза в другом штате не должен менять прокси.
            verifier.set_target_state("TX")
            self.assertEqual(verifier.target_state, "ca")
            self.assertEqual(verifier.proxy, rec_ca["proxy"])

            # Сессия без штата должна сбросить штат случайного вуза из __init__,
            # а remember_state — зафиксировать таймзону/вуз без изменения proxy URL.
            rec_any = proxy_session.create_session(9002, "")
            original_proxy = rec_any["proxy"]
            self.assertNotIn("-state-", original_proxy)
            proxy_session.remember_state(9002, "CA")
            self.assertEqual(proxy_session.get_session(9002)["proxy"], original_proxy)

            verifier2 = BaseSheerIDVerifier(
                verification_id="abc",
                program_id="prog",
                proxy=base,
            )
            self.addCleanup(verifier2.close)
            verifier2.set_target_state("AZ")
            proxy_session.apply_to_verifier(verifier2, 9002)
            self.assertEqual(verifier2.proxy, original_proxy)
            self.assertEqual(verifier2.target_state, "")
            self.assertEqual(verifier2.timezone, "America/Los_Angeles")
            proxy_session.clear_session(9001)
            proxy_session.clear_session(9002)


class TerminalDecisionBurnTests(unittest.TestCase):
    """Terminal intake codes burn the verificationId; no retry credit spend."""

    def _verifier_with_response(self, data, status=400):
        verifier = BaseSheerIDVerifier(verification_id="vid-burn-test")
        self.addCleanup(verifier.close)
        verifier._send_request = lambda method, url, body=None, timeout=None: (data, status)
        return verifier

    def test_each_terminal_code_burns(self):
        for code in (
            "fraudRulesReject",
            "verificationLimitExceeded",
            "docReviewLimitExceeded",
        ):
            verifier = self._verifier_with_response(
                {"currentStep": "error", "errorIds": [code]}
            )
            verifier._request(
                "POST",
                "https://services.sheerid.com/rest/v2/verification/"
                "vid-burn-test/step/collectStudentPersonalInfo",
                {},
            )
            self.assertTrue(verifier.burned, code)
            self.assertIn("vid-burn-test", verifier._burned_ids)

    def test_terminal_code_in_body_text_burns(self):
        verifier = self._verifier_with_response(
            {"currentStep": "error", "message": "hit verificationLimitExceeded"}
        )
        verifier._request("POST", "https://x/step/docUpload", {})
        self.assertTrue(verifier.burned)

    def test_non_terminal_code_does_not_burn(self):
        verifier = self._verifier_with_response(
            {"currentStep": "error", "errorIds": ["invalidCaptchaToken"]}
        )
        verifier._request(
            "POST",
            "https://x/step/collectStudentPersonalInfo",
            {},
        )
        self.assertFalse(verifier.burned)


if __name__ == "__main__":
    unittest.main()
